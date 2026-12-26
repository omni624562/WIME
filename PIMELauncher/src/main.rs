#![windows_subsystem = "windows"]

use pimelauncher::backend_manager::BackendManager;
use pimelauncher::backend_registry::BackendRegistry;
use pimelauncher::pipe_server;
use std::path::PathBuf;
use tracing::{error, info, warn};

/// Spawns and monitors the worker process, restarting it if it exits.
async fn run_watchdog(original_args: &[String]) {
    let exe = std::env::current_exe().expect("Failed to get current exe");

    // Prepare worker arguments: keep original args and add /worker
    let mut worker_args: Vec<String> = original_args.iter().skip(1).cloned().collect();
    if !worker_args.iter().any(|arg| arg == "/worker") {
        worker_args.push("/worker".to_string());
    }

    info!("Watchdog started. Monitoring worker...");

    const CREATE_NEW_CONSOLE: u32 = 0x00000010;

    let mut backoff = pimelauncher::backoff::Backoff::for_restarts();
    loop {
        info!("Spawning worker process...");
        let mut command = tokio::process::Command::new(&exe);
        command.args(&worker_args);

        // If /console was requested, spawn the worker in its own new console window
        if original_args.iter().any(|arg| arg == "/console") {
            command.creation_flags(CREATE_NEW_CONSOLE);
        } else {
            // In background mode, we MUST detach I/O. If we inherit invalid handles
            // (e.g. when running as a service), logging to stdout/stderr can block the process.
            command.stdout(std::process::Stdio::null());
            command.stderr(std::process::Stdio::null());
            command.stdin(std::process::Stdio::null());
        }

        let mut child = match command.spawn() {
            Ok(c) => c,
            Err(e) => {
                let delay = backoff.next_delay(std::time::Duration::ZERO);
                error!(
                    "Failed to spawn worker process: {}. Retrying in {:?}...",
                    e, delay
                );
                tokio::time::sleep(delay).await;
                continue;
            }
        };
        let started = std::time::Instant::now();

        tokio::select! {
            status = child.wait() => {
                let delay = backoff.next_delay(started.elapsed());
                warn!("Worker process exited with status: {:?}. Restarting in {:?}...", status, delay);
                tokio::time::sleep(delay).await;
            }
            _ = wait_for_quit_event() => {
                info!("Quit event received. Terminating worker and watchdog...");
                let _ = child.kill().await;
                return;
            }
        }
    }
}

/// Signals the named quit event to notify all running instances to exit.
fn signal_quit_event() {
    use windows::core::w;
    use windows::Win32::Foundation::CloseHandle;
    use windows::Win32::System::Threading::{CreateEventW, SetEvent};

    unsafe {
        // Create or open the event
        if let Ok(handle) = CreateEventW(None, true, false, w!("PIMELauncher2_QuitEvent")) {
            let _ = SetEvent(handle);
            let _ = CloseHandle(handle);
            println!("Quit signal sent.");
        }
    }
}

/// Waits asynchronously for the named quit event to be signaled.
async fn wait_for_quit_event() {
    use windows::core::w;
    use windows::Win32::Foundation::CloseHandle;
    use windows::Win32::System::Threading::{CreateEventW, WaitForSingleObject, INFINITE};

    // We use a dedicated thread to wait because WaitForSingleObject is blocking.
    tokio::task::spawn_blocking(move || {
        unsafe {
            // Create or open the event (manual reset = true)
            if let Ok(handle) = CreateEventW(None, true, false, w!("PIMELauncher2_QuitEvent")) {
                let _ = WaitForSingleObject(handle, INFINITE);
                let _ = CloseHandle(handle);
            }
        }
    })
    .await
    .ok();
}

#[tokio::main]
async fn main() {
    setup_error_mode();

    let args: Vec<String> = std::env::args().collect();
    let is_worker = args.iter().any(|arg| arg == "/worker");
    let show_console = args.iter().any(|arg| arg == "/console");
    let is_quit = args.iter().any(|arg| arg == "/quit");

    if is_quit {
        signal_quit_event();
        return;
    }

    if show_console {
        setup_console();
        tracing_subscriber::fmt().with_ansi(true).init();
    } else if let Some(log) = pimelauncher::logfile::LogFile::default_location() {
        // In background mode stdout does not exist (GUI subsystem): warnings and
        // errors go to %LOCALAPPDATA%\PIME\PIMELauncher.log (see logfile.rs)
        tracing_subscriber::fmt()
            .with_ansi(false)
            .with_max_level(tracing::Level::WARN)
            .with_writer(log)
            .init();
    } else {
        // Writing to a non-existent stdout in a GUI subsystem app can cause hangs.
        tracing_subscriber::fmt()
            .with_ansi(false)
            .with_max_level(tracing::Level::WARN)
            .with_writer(std::io::sink)
            .init();
    }

    // Ensure single instance (using a named mutex)
    // The Watchdog process (parent) holds this mutex.
    let _mutex = if !is_worker {
        match create_single_instance_mutex("PIMELauncher2_WatchdogMutex") {
            Ok(m) => Some(m),
            Err(_) => {
                error!("Another instance of PIMELauncher2 Watchdog is already running.");
                std::process::exit(1);
            }
        }
    } else {
        None
    };

    if !is_worker {
        run_watchdog(&args).await;
    } else {
        run_worker().await;
    }
}

/// Disables Windows error reporting dialogs to prevent blocking background processes.
fn setup_error_mode() {
    use windows::Win32::System::Diagnostics::Debug::{
        SetErrorMode, SEM_FAILCRITICALERRORS, SEM_NOALIGNMENTFAULTEXCEPT, SEM_NOGPFAULTERRORBOX,
        SEM_NOOPENFILEERRORBOX,
    };
    unsafe {
        SetErrorMode(
            SEM_FAILCRITICALERRORS
                | SEM_NOGPFAULTERRORBOX
                | SEM_NOALIGNMENTFAULTEXCEPT
                | SEM_NOOPENFILEERRORBOX,
        );
    }
}

/// Core logic for the PIME Worker process.
async fn run_worker() {
    pimelauncher::power::disable_throttling_for_this_process();
    let pipe_name =
        pimelauncher::acl::launcher_pipe_name().expect("cannot determine the user SID and session");
    let legacy_pipe_name = pimelauncher::acl::legacy_launcher_pipe_name();

    info!(
        "Starting PIMELauncher2 Worker on pipe: {} (and {:?})",
        pipe_name, legacy_pipe_name
    );

    let pime_root = resolve_pime_root_dir();
    info!("Using PIME root directory: {:?}", pime_root);

    let registry = BackendRegistry::load(&pime_root);
    print_diagnostics(&registry);

    start_claude(&pime_root);
    tokio::spawn(run_update_checks(pime_root));

    let backend_manager = BackendManager::new(registry);
    // apps that loaded PIMETextService.dll before an upgrade still use the old
    // name (acl::legacy_launcher_pipe_name)
    if let Some(legacy) = legacy_pipe_name {
        let legacy_server = pipe_server::PipeServer::new(legacy, backend_manager.clone());
        tokio::spawn(async move { legacy_server.run().await });
    }
    // start the backends now, not when the first key is typed
    backend_manager.prewarm().await;
    let server = pipe_server::PipeServer::new(pipe_name, backend_manager);
    server.run().await;
}

/// Starts Claude 改寫與翻譯 (cinbase-rs/src/bin/wime-claude), which waits for its
/// hotkey. It ends at once unless the user switched it on, or when it runs already.
fn start_claude(pime_root: &std::path::Path) {
    let program = pime_root.join("cinbase_rs").join("wime-claude.exe");
    if !program.is_file() {
        return;
    }
    let result = std::process::Command::new(&program)
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .spawn();
    if let Err(e) = result {
        warn!("Cannot start {}: {}", program.display(), e);
    }
}

/// Runs the settings tool's daily update check (cinbase-rs/src/configtool/update.rs)
/// a while after logon and every few hours. It ends at once unless the user switched
/// the check on, and itself sees to it that it looks at most once a day.
async fn run_update_checks(pime_root: PathBuf) {
    use std::time::Duration;
    const FIRST: Duration = Duration::from_secs(5 * 60);
    const EVERY: Duration = Duration::from_secs(4 * 60 * 60);
    let tool = pime_root.join("cinbase_rs").join("wime-config.exe");
    let mut delay = FIRST;
    loop {
        tokio::time::sleep(delay).await;
        delay = EVERY;
        if !tool.is_file() {
            continue;
        }
        // waiting for it also keeps two from running at once (it stays while its
        // notification does)
        let result = tokio::process::Command::new(&tool)
            .arg("update-check")
            .stdin(std::process::Stdio::null())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .status()
            .await;
        if let Err(e) = result {
            warn!("Cannot start the update check: {}", e);
        }
    }
}

/// Prints available backends and GUID mappings for debugging.
fn print_diagnostics(registry: &BackendRegistry) {
    info!("Available Backends:");
    for (name, config) in &registry.backends {
        info!("  - {}:", name);
        info!("      Command: {}", config.command);
        info!("      Params:  {}", config.params);
        info!("      CWD:     {}", config.working_dir);
    }

    info!("GUID Mappings:");
    for (guid, backend) in &registry.guid_to_backend {
        info!("  {} -> {}", guid, backend);
    }
}

/// Resolves the PIME root directory.
fn resolve_pime_root_dir() -> PathBuf {
    let exe_path = std::env::current_exe().unwrap_or_default();
    let pime_root = exe_path
        .parent()
        .map(|p| p.to_path_buf())
        .unwrap_or_else(|| PathBuf::from("."));

    info!("Executable path: {:?}", exe_path);
    info!("Resolved PIME root: {:?}", pime_root);

    pime_root
}

/// Creates a named mutex to ensure only one instance of the launcher is running.
fn create_single_instance_mutex(
    name: &str,
) -> Result<windows::Win32::Foundation::HANDLE, std::io::Error> {
    use windows::core::PCWSTR;
    use windows::Win32::Foundation::{CloseHandle, GetLastError, ERROR_ALREADY_EXISTS};
    use windows::Win32::System::Threading::CreateMutexW;

    let mut name_utf16: Vec<u16> = name.encode_utf16().collect();
    name_utf16.push(0);

    unsafe {
        match CreateMutexW(None, false, PCWSTR(name_utf16.as_ptr())) {
            Ok(handle) => {
                if GetLastError() == ERROR_ALREADY_EXISTS {
                    let _ = CloseHandle(handle);
                    return Err(std::io::Error::from_raw_os_error(
                        ERROR_ALREADY_EXISTS.0 as i32,
                    ));
                }
                Ok(handle)
            }
            Err(e) => Err(std::io::Error::other(e.to_string())),
        }
    }
}

/// Allocates a console window and enables ANSI color support.
fn setup_console() {
    use windows::Win32::System::Console::{
        AllocConsole, AttachConsole, GetConsoleMode, GetStdHandle, SetConsoleMode,
        ATTACH_PARENT_PROCESS, ENABLE_VIRTUAL_TERMINAL_PROCESSING, STD_ERROR_HANDLE,
        STD_OUTPUT_HANDLE,
    };
    unsafe {
        // Try to allocate a new console window first (as requested for separate windows)
        if AllocConsole().is_err() {
            // If AllocConsole fails (e.g. already has one), try attaching to parent as fallback
            if AttachConsole(ATTACH_PARENT_PROCESS).is_err() {
                return;
            }
        }

        // Enable ANSI support for both stdout and stderr
        for handle_type in [STD_OUTPUT_HANDLE, STD_ERROR_HANDLE] {
            if let Ok(handle) = GetStdHandle(handle_type) {
                let mut mode = Default::default();
                if GetConsoleMode(handle, &mut mode).is_ok() {
                    mode |= ENABLE_VIRTUAL_TERMINAL_PROCESSING;
                    let _ = SetConsoleMode(handle, mode);
                }
            }
        }
    }
}
