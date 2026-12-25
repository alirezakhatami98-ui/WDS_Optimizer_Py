import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";

export const IPC_PROTOCOL_VERSION = 1;

export type AdapterMessage = {
  protocol_version: number;
  request_id: string | null;
  type: string;
  payload: Record<string, unknown>;
};

export type AdapterRequestType = "load_network" | "unload_network" | "run_optimization" | "cancel" | "shutdown";

export async function startPythonAdapter(): Promise<void> {
  await invoke("start_python_adapter");
}

export async function stopPythonAdapter(): Promise<void> {
  await invoke("stop_python_adapter");
}

export async function sendAdapterMessage(
  type: AdapterRequestType,
  payload: Record<string, unknown> = {},
  requestId = crypto.randomUUID(),
): Promise<string> {
  const message = {
    protocol_version: IPC_PROTOCOL_VERSION,
    request_id: requestId,
    type,
    payload,
  };
  await invoke("send_python_adapter_message", {
    message: JSON.stringify(message),
  });
  return requestId;
}

export async function subscribeAdapter(
  onMessage: (message: AdapterMessage) => void,
  onExit?: () => void,
): Promise<UnlistenFn> {
  const unlistenMessage = await listen<string>("python-adapter-message", (event) => {
    try {
      const message = JSON.parse(event.payload) as AdapterMessage;
      if (message && typeof message === "object" && message.protocol_version === IPC_PROTOCOL_VERSION) {
        onMessage(message);
      }
    } catch {
      onMessage({
        protocol_version: IPC_PROTOCOL_VERSION,
        request_id: null,
        type: "protocol_error",
        payload: { message: "The desktop shell received an invalid adapter frame." },
      });
    }
  });
  const unlistenExit = await listen("python-adapter-exited", () => onExit?.());
  return () => {
    unlistenMessage();
    unlistenExit();
  };
}
