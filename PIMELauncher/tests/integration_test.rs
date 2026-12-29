use pimelauncher::backend_manager::BackendManager;
use pimelauncher::backend_registry::{BackendConfig, BackendRegistry};
use pimelauncher::pipe_server::PipeServer;
use std::collections::HashMap;
use std::fs;
use std::path::PathBuf;
use std::time::Duration;
use tempfile::tempdir;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::net::windows::named_pipe::{ClientOptions, PipeMode};
use tokio::time::timeout;

use pimelauncher::testing::*;

type TestResult = Result<(), Box<dyn std::error::Error + Send + Sync>>;

async fn send_msg<W: tokio::io::AsyncWriteExt + Unpin>(writer: &mut W, msg: &str) -> TestResult {
    writer.write_all(msg.as_bytes()).await?;
    writer.write_all(b"\n").await?;
    writer.flush().await?;
    Ok(())
}

async fn read_line<R: tokio::io::AsyncBufReadExt + Unpin>(
    lines: &mut tokio::io::Lines<R>,
) -> Result<String, Box<dyn std::error::Error + Send + Sync>> {
    let line = timeout(Duration::from_secs(5), lines.next_line())
        .await
        .map_err(|_| "Timeout reading from pipe")??;
    line.ok_or_else(|| "EOF unexpected".into())
}

async fn setup_test_environment(pipe_name: &str) -> (BackendManager, PathBuf) {
    let dir = tempdir().unwrap();
    let pime_root = dir.keep(); // This prevents the directory from being deleted

    let mock_backend_exe = env!("CARGO_BIN_EXE_mock_backend");

    fs::copy(mock_backend_exe, pime_root.join("mock_backend.exe")).unwrap();

    // Create configurations and mappings manually for the registry
    let configs = vec![
        BackendConfig {
            name: "echo".to_string(),
            command: "mock_backend.exe".to_string(),
            working_dir: "".to_string(),
            params: "--scenario echo".to_string(),
        },
        BackendConfig {
            name: "crash".to_string(),
            command: "mock_backend.exe".to_string(),
            working_dir: "".to_string(),
            params: "--scenario crash".to_string(),
        },
        BackendConfig {
            name: "hang".to_string(),
            command: "mock_backend.exe".to_string(),
            working_dir: "".to_string(),
            params: "--scenario hang".to_string(),
        },
        BackendConfig {
            name: "quiet".to_string(),
            command: "mock_backend.exe".to_string(),
            working_dir: "".to_string(),
            params: "--scenario quiet".to_string(),
        },
        BackendConfig {
            name: "fail".to_string(),
            command: "non_existent.exe".to_string(),
            working_dir: "".to_string(),
            params: "".to_string(),
        },
    ];

    let mut guid_to_backend = HashMap::new();
    guid_to_backend.insert(GUID_TEST_ECHO.to_string(), "echo".to_string());
    guid_to_backend.insert(GUID_TEST_CRASH.to_string(), "crash".to_string());
    guid_to_backend.insert(GUID_TEST_HANG.to_string(), "hang".to_string());
    guid_to_backend.insert(GUID_TEST_FAIL.to_string(), "fail".to_string());
    guid_to_backend.insert(GUID_TEST_QUIET.to_string(), "quiet".to_string());

    let registry = BackendRegistry::with_configs(configs, guid_to_backend, &pime_root);
    let manager = BackendManager::new(registry);

    let manager_clone = manager.clone();
    let pipe_name_str = pipe_name.to_string();
    tokio::spawn(async move {
        let server = PipeServer::new(pipe_name_str, manager_clone);
        server.run().await;
    });

    tokio::time::sleep(Duration::from_millis(200)).await;

    (manager, pime_root)
}

async fn connect_with_retry(pipe_name: &str) -> tokio::net::windows::named_pipe::NamedPipeClient {
    let mut last_err = None;
    for _ in 0..10 {
        match ClientOptions::new()
            .pipe_mode(PipeMode::Byte)
            .open(pipe_name)
        {
            Ok(client) => return client,
            Err(e) => {
                last_err = Some(e);
                tokio::time::sleep(Duration::from_millis(100)).await;
            }
        }
    }
    panic!("Failed to connect to pipe after retries: {:?}", last_err);
}

#[tokio::test]
async fn test_integration_full() -> TestResult {
    let _ = tracing_subscriber::fmt::try_init();

    let pipe_name = format!(r#"\\.\pipe\pime_test_{}"#, uuid::Uuid::new_v4());
    let (_manager, _pime_root) = setup_test_environment(&pipe_name).await;

    // 1. Test incoming connection handshake (Fallback mode)
    {
        let client = connect_with_retry(&pipe_name).await;
        let (reader, mut writer) = tokio::io::split(client);
        let mut lines = BufReader::new(reader).lines();

        let handshake = format!(r#"{{"method": "init", "id": "{}"}}"#, GUID_TEST_ECHO);
        send_msg(&mut writer, &handshake).await?;

        let reply1 = read_line(&mut lines).await?;
        assert!(reply1.contains(&handshake));

        // 5. Test client incoming message & 6. Forwarding
        send_msg(&mut writer, "Hello Backend").await?;

        let reply2 = read_line(&mut lines).await?;
        assert_eq!(reply2, "REPLY: Hello Backend");
    }

    // 2. Test backend restart
    {
        let client = connect_with_retry(&pipe_name).await;
        let (reader, mut writer) = tokio::io::split(client);
        let mut lines = BufReader::new(reader).lines();

        let handshake = format!(r#"{{"method": "init", "id": "{}"}}"#, GUID_TEST_CRASH);
        send_msg(&mut writer, &handshake).await?;
        let _ = read_line(&mut lines).await?; // skip handshake reply

        send_msg(&mut writer, "CRASH_NOW").await?;

        // Wait for crash and restart
        tokio::time::sleep(Duration::from_millis(1500)).await;

        send_msg(&mut writer, "Still here").await?;
        let resp = read_line(&mut lines).await?;
        assert_eq!(resp, "REPLY: Still here");
    }

    // 3. Test backend timeout
    {
        let client = connect_with_retry(&pipe_name).await;
        let (reader, mut writer) = tokio::io::split(client);
        let mut lines = BufReader::new(reader).lines();

        let handshake = format!(r#"{{"method": "init", "id": "{}"}}"#, GUID_TEST_HANG);
        send_msg(&mut writer, &handshake).await?;
        let _ = read_line(&mut lines).await?; // skip handshake reply

        send_msg(&mut writer, "HANG_NOW").await?;

        // Subsequent message should trigger timeout in BackendManager
        // We send a large block to ensure the pipe buffer fills up
        let large_block = "A".repeat(1024 * 128); // 128KB
        send_msg(&mut writer, &large_block).await?;

        // Timeout is 5s for write + 2s for flush. Let's wait 12s.
        tokio::time::sleep(Duration::from_secs(12)).await;

        // After restart, it should respond again
        send_msg(&mut writer, "Hello again").await?;
        let resp = read_line(&mut lines).await?;
        assert_eq!(resp, "REPLY: Hello again");
    }

    // 4. Test backend start fail
    {
        let client = connect_with_retry(&pipe_name).await;
        let (_reader, mut writer) = tokio::io::split(client);
        let handshake = format!(r#"{{"method": "init", "id": "{}"}}"#, GUID_TEST_FAIL);
        send_msg(&mut writer, &handshake).await?;
        send_msg(&mut writer, "Should not crash server").await?;
        tokio::time::sleep(Duration::from_millis(500)).await;
    }

    // 8. Test two concurrent clients
    let pipe_name_clone = pipe_name.clone();
    let t1 = tokio::spawn(async move {
        let client = connect_with_retry(&pipe_name_clone).await;
        let (reader, mut writer) = tokio::io::split(client);
        let mut lines = BufReader::new(reader).lines();

        let handshake = format!(r#"{{"method": "init", "id": "{}"}}"#, GUID_TEST_ECHO);
        send_msg(&mut writer, &handshake).await?;
        let _ = read_line(&mut lines).await?;

        for i in 0..10 {
            send_msg(&mut writer, &format!("Msg A {}", i)).await?;
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
        for i in 0..10 {
            let line = read_line(&mut lines).await?;
            assert_eq!(line, format!("REPLY: Msg A {}", i));
        }
        Ok::<(), Box<dyn std::error::Error + Send + Sync>>(())
    });

    let pipe_name_clone2 = pipe_name.clone();
    let t2 = tokio::spawn(async move {
        let client = connect_with_retry(&pipe_name_clone2).await;
        let (reader, mut writer) = tokio::io::split(client);
        let mut lines = BufReader::new(reader).lines();

        let handshake = format!(r#"{{"method": "init", "id": "{}"}}"#, GUID_TEST_ECHO);
        send_msg(&mut writer, &handshake).await?;
        let _ = read_line(&mut lines).await?;

        for i in 0..10 {
            send_msg(&mut writer, &format!("Msg B {}", i)).await?;
            tokio::time::sleep(Duration::from_millis(15)).await;
        }
        for i in 0..10 {
            let line = read_line(&mut lines).await?;
            assert_eq!(line, format!("REPLY: Msg B {}", i));
        }
        Ok::<(), Box<dyn std::error::Error + Send + Sync>>(())
    });

    // 7. Test client disconnect (explicitly verify "close" message)
    {
        let client = connect_with_retry(&pipe_name).await;
        let (reader, mut writer) = tokio::io::split(client);
        let mut lines = BufReader::new(reader).lines();

        let handshake = format!(r#"{{"method": "init", "id": "{}"}}"#, GUID_TEST_ECHO);
        send_msg(&mut writer, &handshake).await?;
        let _ = read_line(&mut lines).await?;

        // When we drop the client, the launcher should send {"method":"close"}
        // and the echo backend will reply. We can't easily see it after drop,
        // but we can manually send it to see if it's handled.
        send_msg(&mut writer, r#"{"method":"close"}"#).await?;

        let reply = read_line(&mut lines).await?;
        assert!(reply.contains(r#""method":"close""#));
    }

    t1.await??;
    t2.await??;
    Ok(())
}

#[tokio::test]
async fn test_fragmented_messages() -> TestResult {
    let _ = tracing_subscriber::fmt::try_init();

    let pipe_name = format!(r#"\\.\pipe\pime_frag_{}"#, uuid::Uuid::new_v4());
    let (_manager, _pime_root) = setup_test_environment(&pipe_name).await;

    let client = connect_with_retry(&pipe_name).await;
    let (reader, mut writer) = tokio::io::split(client);
    let mut lines = BufReader::new(reader).lines();

    // 1. Send handshake in two chunks
    let handshake = format!(r#"{{"method": "init", "id": "{}"}}"#, GUID_TEST_ECHO);
    let h1 = &handshake[..handshake.len() / 2];
    let h2 = &handshake[handshake.len() / 2..];

    writer.write_all(h1.as_bytes()).await?;
    writer.flush().await?;
    tokio::time::sleep(Duration::from_millis(50)).await;
    writer.write_all(format!("{}\n", h2).as_bytes()).await?;
    writer.flush().await?;

    let reply = read_line(&mut lines).await?;
    assert!(reply.contains(&handshake));

    // 2. Send message in chunks with remaining data for next message
    // Chunk A: Start of first message
    writer.write_all(b"Hello ").await?;
    writer.flush().await?;
    tokio::time::sleep(Duration::from_millis(50)).await;

    // Chunk B: End of first message + Start of second message
    writer.write_all(b"World\nNext").await?;
    writer.flush().await?;

    // We should get "REPLY: Hello World" immediately
    let reply = read_line(&mut lines).await?;
    assert_eq!(reply, "REPLY: Hello World");

    // Chunk C: End of second message
    tokio::time::sleep(Duration::from_millis(50)).await;
    writer.write_all(b" Message\n").await?;
    writer.flush().await?;

    // We should get "REPLY: Next Message"
    let reply = read_line(&mut lines).await?;
    assert_eq!(reply, "REPLY: Next Message");
    Ok(())
}

/// A backend reply longer than the line limit (the backend echoes what the
/// request carried, e.g. its seqNum) must cost only that reply: the launcher
/// used to stop reading the backend's output altogether, so every client of
/// that backend (大易, 酷倉 and 新酷音 share one) stopped getting replies.
#[tokio::test]
async fn test_oversized_reply_does_not_stop_other_clients() -> TestResult {
    let _ = tracing_subscriber::fmt::try_init();

    let pipe_name = format!(r#"\\.\pipe\pime_long_{}"#, uuid::Uuid::new_v4());
    let (_manager, _pime_root) = setup_test_environment(&pipe_name).await;
    let handshake = format!(r#"{{"method": "init", "id": "{}"}}"#, GUID_TEST_ECHO);

    let mut clients = Vec::new();
    for _ in 0..2 {
        let client = connect_with_retry(&pipe_name).await;
        let (reader, mut writer) = tokio::io::split(client);
        let mut lines = BufReader::new(reader).lines();
        send_msg(&mut writer, &handshake).await?;
        read_line(&mut lines).await?;
        clients.push((lines, writer));
    }
    let (mut lines_b, mut writer_b) = clients.pop().unwrap();
    let (_lines_a, mut writer_a) = clients.pop().unwrap();

    // within the client line limit; the echoed reply is not
    let long = "x".repeat(pimelauncher::protocol::MAX_MESSAGE_LINE_LENGTH - 16);
    send_msg(&mut writer_a, &long).await?;
    tokio::time::sleep(Duration::from_millis(300)).await;

    send_msg(&mut writer_b, "still there?").await?;
    assert_eq!(read_line(&mut lines_b).await?, "REPLY: still there?");
    Ok(())
}

/// A client leaving sends the backend "close", which it does not answer. The
/// watchdog took that for a request still waiting and, 15 s later with no other
/// reply, killed the healthy backend: all three input methods lost what was
/// being typed whenever an app was closed and nobody typed for 15 s.
#[tokio::test]
async fn test_backend_survives_idle_after_a_client_leaves() -> TestResult {
    let _ = tracing_subscriber::fmt::try_init();

    let pipe_name = format!(r#"\\.\pipe\pime_quiet_{}"#, uuid::Uuid::new_v4());
    let (_manager, _pime_root) = setup_test_environment(&pipe_name).await;
    let handshake = format!(r#"{{"method": "init", "id": "{}"}}"#, GUID_TEST_QUIET);
    let pid_of = |reply: &str| {
        reply
            .split_whitespace()
            .nth(1)
            .unwrap_or_default()
            .to_string()
    };

    let client = connect_with_retry(&pipe_name).await;
    let (reader, mut writer) = tokio::io::split(client);
    let mut lines = BufReader::new(reader).lines();
    send_msg(&mut writer, &handshake).await?;
    let pid = pid_of(&read_line(&mut lines).await?);

    // another app connects and goes away: the launcher sends "close"
    {
        let other = connect_with_retry(&pipe_name).await;
        let (other_reader, mut other_writer) = tokio::io::split(other);
        let mut other_lines = BufReader::new(other_reader).lines();
        send_msg(&mut other_writer, &handshake).await?;
        read_line(&mut other_lines).await?;
        // apps close a while after their last reply (the watchdog only counts a
        // request newer than the last output)
        tokio::time::sleep(Duration::from_secs(1)).await;
    }

    tokio::time::sleep(Duration::from_secs(17)).await;
    send_msg(&mut writer, "still the same backend?").await?;
    let reply = read_line(&mut lines).await?;
    assert!(
        reply.ends_with("REPLY: still the same backend?"),
        "{}",
        reply
    );
    assert_eq!(pid_of(&reply), pid, "the backend was restarted");
    Ok(())
}

/// What PIMETextService does (PIMEClient::connectPipe, two attempts): wait until an
/// instance is free, then open it. Another client can take it in between.
fn connect_like_the_dll(pipe_name: &str) -> bool {
    use windows::core::HSTRING;
    use windows::Win32::System::Pipes::WaitNamedPipeW;
    for _ in 0..2 {
        if unsafe { WaitNamedPipeW(&HSTRING::from(pipe_name), 750) }.as_bool()
            && std::fs::OpenOptions::new()
                .read(true)
                .write(true)
                .open(pipe_name)
                .is_ok()
        {
            return true;
        }
    }
    false
}

/// Switching the input method for the whole session makes every window reconnect at
/// the same moment. With a single waiting pipe instance only one of them got it and
/// the others gave up: those windows had no input method until the next key.
#[tokio::test(flavor = "multi_thread")]
async fn test_many_windows_connect_at_once() {
    let pipe_name = format!(r"\\.\pipe\PIME_Test_Burst_{}", uuid::Uuid::new_v4());
    let (_manager, _pime_root) = setup_test_environment(&pipe_name).await;

    const WINDOWS: usize = 16;
    let mut failed = 0;
    for _ in 0..30 {
        let start = std::sync::Arc::new(std::sync::Barrier::new(WINDOWS));
        let windows: Vec<_> = (0..WINDOWS)
            .map(|_| {
                let (start, name) = (start.clone(), pipe_name.clone());
                std::thread::spawn(move || {
                    start.wait();
                    connect_like_the_dll(&name)
                })
            })
            .collect();
        failed += tokio::task::spawn_blocking(move || {
            windows
                .into_iter()
                .map(|w| w.join().unwrap())
                .filter(|ok| !ok)
                .count()
        })
        .await
        .unwrap();
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    assert_eq!(failed, 0, "windows that could not connect");
}

/// A hung backend must be restarted although the user keeps typing: every window
/// reconnects and sends a new init, which used to restart the 15 s countdown.
#[tokio::test(flavor = "multi_thread")]
async fn test_hung_backend_restarts_while_the_user_keeps_typing() -> TestResult {
    let pipe_name = format!(r"\\.\pipe\PIME_Test_Hang_{}", uuid::Uuid::new_v4());
    let (_manager, _pime_root) = setup_test_environment(&pipe_name).await;
    let handshake = format!(r#"{{"method": "init", "id": "{}"}}"#, GUID_TEST_HANG);

    let (reader, mut writer) = tokio::io::split(connect_with_retry(&pipe_name).await);
    let mut lines = BufReader::new(reader).lines();
    send_msg(&mut writer, &handshake).await?;
    read_line(&mut lines).await?;
    send_msg(&mut writer, "HANG_NOW").await?;

    let started = std::time::Instant::now();
    while started.elapsed() < Duration::from_secs(30) {
        let (reader, mut writer) = tokio::io::split(connect_with_retry(&pipe_name).await);
        let mut lines = BufReader::new(reader).lines();
        send_msg(&mut writer, &handshake).await?;
        if let Ok(Ok(Some(_))) = timeout(Duration::from_secs(2), lines.next_line()).await {
            assert!(
                started.elapsed() > Duration::from_secs(10),
                "it never hung: {:?}",
                started.elapsed()
            );
            return Ok(());
        }
    }
    Err("the hung backend was not restarted within 30 s".into())
}

/// More windows than the 254 instances that used to be the limit.
#[tokio::test(flavor = "multi_thread")]
async fn test_more_than_254_windows() {
    let pipe_name = format!(r"\\.\pipe\PIME_Test_Many_{}", uuid::Uuid::new_v4());
    let (_manager, _pime_root) = setup_test_environment(&pipe_name).await;
    let mut windows = Vec::new();
    for _ in 0..300 {
        windows.push(connect_with_retry(&pipe_name).await);
    }
    assert_eq!(windows.len(), 300);
}
