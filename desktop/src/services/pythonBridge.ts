import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";

export const IPC_PROTOCOL_VERSION = 1;

const ADAPTER_EVENT_TYPES = new Set([
  "ready",
  "accepted",
  "progress",
  "ack",
  "result",
  "error",
  "protocol_error",
  "history_list",
  "history_item",
  "history_result",
  "history_batch_points",
  "history_snapshot_exported",
  "history_snapshot_imported",
  "result_exported",
  "report_capability",
  "report_exported",
  "plugin_source_inspected",
  "plugin_source_registered",
  "sensitivity_progress",
  "sensitivity_point",
  "sensitivity_completed",
  "sensitivity_report_exported",
]);

export type AdapterMessage = {
  protocol_version: number;
  request_id: string | null;
  type: string;
  payload: Record<string, unknown>;
};

export type AdapterRequestType = "list_algorithms" | "list_algorithm_manager" | "inspect_plugin_source" | "register_inspected_plugin" | "trust_registered_plugin" | "refresh_registered_plugin" | "revoke_registered_plugin" | "remove_registered_plugin" | "load_network" | "unload_network" | "run_optimization" | "cancel" | "shutdown" | "list_history" | "get_history_item" | "rename_history_item" | "delete_history_item" | "open_history_result" | "export_history_snapshot" | "import_history_snapshot" | "export_result" | "export_report" | "get_report_capability" | "list_sensitivity_parameters" | "validate_sensitivity_plan" | "start_sensitivity_batch" | "cancel_sensitivity_batch" | "list_sensitivity_batch_points" | "export_sensitivity_batch";

function protocolError(message: string): AdapterMessage {
  return {
    protocol_version: IPC_PROTOCOL_VERSION,
    request_id: null,
    type: "protocol_error",
    payload: { message },
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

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
    let parsed: unknown;
    try {
      parsed = JSON.parse(event.payload) as unknown;
    } catch {
      onMessage(protocolError("The desktop shell received invalid JSON from the Python adapter."));
      return;
    }

    if (
      !isRecord(parsed) ||
      parsed.protocol_version !== IPC_PROTOCOL_VERSION ||
      !(
        parsed.request_id === null ||
        (typeof parsed.request_id === "string" &&
          parsed.request_id.length > 0 &&
          parsed.request_id.length <= 128)
      ) ||
      typeof parsed.type !== "string" ||
      !ADAPTER_EVENT_TYPES.has(parsed.type) ||
      !isRecord(parsed.payload)
    ) {
      onMessage(protocolError(
        "The Python adapter sent an invalid or incompatible IPC envelope. Reconnect the engine."
      ));
      return;
    }

    onMessage(parsed as unknown as AdapterMessage);
  });
  const unlistenExit = await listen("python-adapter-exited", () => onExit?.());
  return () => {
    unlistenMessage();
    unlistenExit();
  };
}
