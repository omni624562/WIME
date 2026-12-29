use crate::acl::PipeSecurityAttributes;
use crate::backend_manager::BackendManager;
use crate::client_session::ClientSession;
use crate::protocol::{self};
use futures::StreamExt; // For next() on FramedRead
use tokio::io::{AsyncRead, AsyncWrite};
use tokio::net::windows::named_pipe::{NamedPipeServer, PipeMode, ServerOptions};
use tokio_util::codec::{FramedRead, FramedWrite, LinesCodec};
use tracing::{error, info};
use uuid::Uuid;

#[derive(Clone)]
pub struct PipeServer {
    pipe_name: String,
    manager: BackendManager,
}

/// How many pipe instances wait for a client at the same time. Every window
/// connects again at the same moment when the input method is switched for the
/// whole session or the backend restarts. With one waiting instance only one of
/// them got it: PIMETextService sees an instance is free, loses it to another
/// window, and gives up after two tries.
const WAITING_INSTANCES: usize = 16;

impl PipeServer {
    pub fn new(pipe_name: String, manager: BackendManager) -> Self {
        Self { pipe_name, manager }
    }

    /// Starts the named pipe server: WAITING_INSTANCES loops that each keep one
    /// instance waiting and spawn a handler for each connected client.
    pub async fn run(&self) {
        // the first instance makes sure that the name is ours; the others join it
        let first = self.create_instance(true).await;
        let others = (1..WAITING_INSTANCES).map(|_| async {
            let instance = self.create_instance(false).await;
            self.accept_clients(instance).await
        });
        tokio::join!(
            self.accept_clients(first),
            futures::future::join_all(others)
        );
    }

    /// Creates a pipe instance, retrying until it works.
    async fn create_instance(&self, is_first_instance: bool) -> NamedPipeServer {
        // e.g. the name is taken by another process: retry, but not every second forever
        let mut backoff = crate::backoff::Backoff::for_restarts();
        loop {
            let mut options = ServerOptions::new();
            options.first_pipe_instance(is_first_instance);
            // no max_instances: at a limit every loop slept in the backoff below, and
            // new windows had no input method for up to 30 s after others had closed
            options.pipe_mode(PipeMode::Byte);

            let created = {
                let sa =
                    PipeSecurityAttributes::new().expect("Failed to create PipeSecurityAttributes");
                // Tokio 1.x allows creating with raw security attributes
                unsafe {
                    options.create_with_security_attributes_raw(
                        &self.pipe_name,
                        &sa.sa as *const _ as *mut std::ffi::c_void,
                    )
                }
            };
            match created {
                Ok(server) => return server,
                Err(e) => {
                    let delay = backoff.next_delay(std::time::Duration::ZERO);
                    error!(
                        "Failed to create named pipe server {}: {}. Retrying in {:?}",
                        self.pipe_name, e, delay
                    );
                    tokio::time::sleep(delay).await;
                }
            }
        }
    }

    /// Hands each client of this instance to a handler and waits for the next one
    /// on a new instance.
    async fn accept_clients(&self, mut server: NamedPipeServer) {
        loop {
            match server.connect().await {
                Ok(_) => {
                    info!("Client connection accepted.");
                    let manager = self.manager.clone();
                    tokio::spawn(async move {
                        let (reader, writer) = tokio::io::split(server);
                        Self::handle_client(manager, reader, writer).await;
                    });
                }
                Err(e) => {
                    error!("Failed to accept client connection: {}", e);
                    tokio::time::sleep(std::time::Duration::from_millis(100)).await;
                }
            }
            // only now: creating an instance can wait (backoff), and must not hold up
            // the client that was just accepted
            server = self.create_instance(false).await;
        }
    }
    /// Generic implementation of the client handler to allow unit testing with mocked I/O.
    pub async fn handle_client<R, W>(manager: BackendManager, pipe_reader: R, pipe_writer: W)
    where
        R: AsyncRead + Unpin + Send + 'static,
        W: AsyncWrite + Unpin + Send + 'static,
    {
        let (mut client, backend_name) =
            match Self::accept_client(&manager, pipe_reader, pipe_writer).await {
                Ok(v) => v,
                Err(e) => {
                    error!("Failed to accept client: {}", e);
                    return;
                }
            };

        // Run the session
        client.run().await;

        // Phase 3: Cleanup on disconnect
        info!(
            "Client disconnected: id={}, backend={}",
            client.id(),
            backend_name
        );
        manager.unregister_client(client.id(), &backend_name).await;
    }

    /// Performs the handshake and initializes the client session.
    async fn accept_client<R, W>(
        manager: &BackendManager,
        pipe_reader: R,
        pipe_writer: W,
    ) -> Result<(ClientSession<R, W>, String), String>
    where
        R: AsyncRead + Unpin + Send + 'static,
        W: AsyncWrite + Unpin + Send + 'static,
    {
        let client_id = Uuid::new_v4().to_string();
        info!("Client connected: id={}", client_id);

        let mut line_reader = FramedRead::new(
            pipe_reader,
            LinesCodec::new_with_max_length(protocol::MAX_MESSAGE_LINE_LENGTH),
        );
        let line_writer = FramedWrite::new(
            pipe_writer,
            LinesCodec::new_with_max_length(protocol::MAX_MESSAGE_LINE_LENGTH),
        );

        let mut backend_name_opt = None;
        let mut handshake_line = None;

        // Phase 1: Wait for initial handshake.
        // Bound each read so a client that connects but never sends a handshake
        // cannot pin a pipe instance (and its handler task) forever.
        const HANDSHAKE_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(10);
        loop {
            let result = match tokio::time::timeout(HANDSHAKE_TIMEOUT, line_reader.next()).await {
                Ok(Some(result)) => result,
                Ok(None) => break, // client closed the pipe before handshaking
                Err(_) => {
                    return Err(format!("Handshake timed out for client {}", client_id));
                }
            };
            match result {
                Ok(line) => {
                    if line.is_empty() {
                        continue;
                    }

                    let input_method_guid = match protocol::parse_client_handshake(&line) {
                        Ok(g) => g,
                        Err(e) => {
                            return Err(format!("Handshake error from {}: {}", client_id, e));
                        }
                    };

                    let backend_name = match manager.resolve_backend(&input_method_guid) {
                        Some(n) => n,
                        None => {
                            let msg = format!(
                                "Backend not found for text service GUID: {} from {}",
                                input_method_guid, client_id
                            );
                            return Err(msg);
                        }
                    };

                    info!(
                        "Client {} handshake successful, mapped to backend: {}",
                        client_id, backend_name
                    );

                    backend_name_opt = Some(backend_name);
                    handshake_line = Some(line);
                    break;
                }
                Err(e) => {
                    return Err(format!("Error reading from client {}: {}", client_id, e));
                }
            }
        }

        let backend_name = match backend_name_opt {
            Some(name) => name,
            None => {
                return Err(format!(
                    "Client disconnected before handshake: id={}",
                    client_id
                ));
            }
        };

        let backend_writer = match manager.get_backend_input(&backend_name).await {
            Some(tx) => tx,
            None => {
                return Err(format!(
                    "Failed to get backend input channel for {}",
                    backend_name
                ));
            }
        };
        let backend_reader = manager.register_client(client_id.clone()).await;

        // Phase 2: Construct the fully authenticated session and run it
        let session = ClientSession::new(
            client_id.clone(),
            line_reader,
            line_writer,
            backend_writer.clone(),
            backend_reader,
        );

        // Forward the handshake itself to the backend directly via channel
        let formatted_handshake =
            protocol::format_backend_input(&client_id, handshake_line.as_deref().unwrap());
        if let Err(e) = backend_writer.send(formatted_handshake).await {
            // The client was already registered above; drop it so its Sender does
            // not linger in the clients map on this error path.
            manager.unregister_client(&client_id, &backend_name).await;
            return Err(format!("Failed to forward handshake to backend: {}", e));
        }

        Ok((session, backend_name))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::backend_registry::BackendRegistry;
    use tokio_test::io::Builder;

    #[tokio::test]
    async fn test_handle_client_fragmented() {
        // Setup manager with an empty registry and manually add test mapping
        let mut registry = BackendRegistry::new();
        registry.guid_to_backend.insert(
            crate::testing::GUID_TEST_ECHO.to_lowercase(),
            "echo".to_string(),
        );
        registry.backends.insert(
            "echo".to_string(),
            crate::backend_registry::BackendConfig {
                name: "echo".to_string(),
                command: "echo".to_string(),
                working_dir: "".to_string(),
                params: "".to_string(),
            },
        );
        let manager = BackendManager::new(registry);
        // Simulate a client sending data in multiple small chunks
        // 1. Handshake split: {"method": "init", "id": "{...}"}\n
        // 2. Data split: "Hello " + "World\nNext" + " Message\n"
        let handshake = format!(
            r#"{{"method": "init", "id": "{}"}}"#,
            crate::testing::GUID_TEST_ECHO
        );
        let h1 = &handshake[..handshake.len() / 2];
        let h2 = &handshake[handshake.len() / 2..];

        let reader = Builder::new()
            .read(h1.as_bytes())
            .read(format!("{}\n", h2).as_bytes())
            .read(b"Hello ")
            .read(b"World\nNext")
            .read(b" Message\n")
            .build();

        let writer = Builder::new().build();

        // Run the handler. It should process all lines and exit on EOF.
        let result = tokio::time::timeout(
            std::time::Duration::from_secs(2),
            PipeServer::handle_client(manager, reader, writer),
        )
        .await;

        assert!(result.is_ok(), "Handler hung or took too long");
    }

    #[tokio::test]
    async fn test_handle_client_utf8_split() {
        let mut registry = BackendRegistry::new();
        registry.guid_to_backend.insert(
            crate::testing::GUID_TEST_ECHO.to_lowercase(),
            "echo".to_string(),
        );
        registry.backends.insert(
            "echo".to_string(),
            crate::backend_registry::BackendConfig {
                name: "echo".to_string(),
                command: "echo".to_string(),
                working_dir: "".to_string(),
                params: "".to_string(),
            },
        );
        let manager = BackendManager::new(registry);
        // '中' is [0xE4, 0xB8, 0xAD]
        // We split it across two reads.
        let handshake = format!(
            r#"{{"method": "init", "id": "{}"}}"#,
            crate::testing::GUID_TEST_ECHO
        );
        let reader = Builder::new()
            .read(format!("{}\n", handshake).as_bytes())
            .read(b"\xE4")
            .read(b"\xB8\xAD\n")
            .build();

        let writer = Builder::new().build();

        let result = tokio::time::timeout(
            std::time::Duration::from_secs(2),
            PipeServer::handle_client(manager, reader, writer),
        )
        .await;

        assert!(
            result.is_ok(),
            "Handler failed to process split UTF-8 character"
        );
    }
}
