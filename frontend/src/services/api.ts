import axios from "axios";

import type {
  AgentSessionResponse,
  Itinerary,
  StreamChannelMessage,
  TripDetailResponse,
  TripEditPayload,
  TripListResponse,
  TripRequestPayload,
  TripSaveResponse,
  WeatherForecastResponse,
} from "../types";

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

const api = axios.create({
  baseURL: API_BASE_URL,
  // 动态城市：web_search + fact_check + 多轮 LLM，需高于单次模型超时叠加
  timeout: 600000,
});

export async function generateTrip(payload: TripRequestPayload): Promise<Itinerary> {
  const response = await api.post<Itinerary>("/trip/generate", payload);
  return response.data;
}

export interface GenerateTripStreamHandlers {
  onMessage?: (message: StreamChannelMessage) => void;
  signal?: AbortSignal;
}

export class TripStreamError extends Error {
  code: string;
  detail?: unknown;

  constructor(code: string, message: string, detail?: unknown) {
    super(message);
    this.name = "TripStreamError";
    this.code = code;
    this.detail = detail;
  }
}

export async function generateTripStream(
  payload: TripRequestPayload,
  handlers: GenerateTripStreamHandlers = {},
): Promise<Itinerary> {
  const response = await fetch(`${API_BASE_URL}/trip/generate/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify(payload),
    signal: handlers.signal,
  });

  if (!response.ok) {
    let detail: unknown = null;
    try {
      detail = await response.json();
    } catch {
      detail = null;
    }
    const message =
      detail &&
      typeof detail === "object" &&
      "detail" in detail &&
      detail.detail &&
      typeof detail.detail === "object" &&
      "message" in detail.detail
        ? String((detail.detail as { message: string }).message)
        : `行程生成失败：后端返回 ${response.status}`;
    throw new TripStreamError("http_error", message, detail);
  }

  if (!response.body) {
    throw new TripStreamError("stream_unavailable", "浏览器未拿到可读的事件流。");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let itinerary: Itinerary | null = null;
  let streamError: TripStreamError | null = null;

  const handleDataLine = (raw: string) => {
    const data = raw.trim();
    if (!data || data === "[DONE]") {
      return;
    }
    const message = JSON.parse(data) as StreamChannelMessage;
    handlers.onMessage?.(message);
    if (message.channel === "itinerary") {
      itinerary = message.itinerary;
    } else if (message.channel === "error") {
      streamError = new TripStreamError(message.code, message.message, message.detail);
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      break;
    }
    buffer += decoder.decode(value, { stream: true });
    const chunks = buffer.split("\n\n");
    buffer = chunks.pop() ?? "";
    for (const chunk of chunks) {
      const lines = chunk.split("\n");
      for (const line of lines) {
        if (line.startsWith("data:")) {
          handleDataLine(line.slice(5).trim());
        }
      }
    }
  }

  if (buffer.trim()) {
    const lines = buffer.split("\n");
    for (const line of lines) {
      if (line.startsWith("data:")) {
        handleDataLine(line.slice(5).trim());
      }
    }
  }

  if (streamError) {
    throw streamError;
  }
  if (!itinerary) {
    throw new TripStreamError("empty_itinerary", "事件流结束但未收到行程结果。");
  }
  return itinerary;
}

export async function getAgentSession(sessionId: string): Promise<AgentSessionResponse> {
  const response = await api.get<AgentSessionResponse>(`/trip/sessions/${sessionId}`);
  return response.data;
}

export async function cancelAgentSession(sessionId: string): Promise<{
  session_id: string;
  cancel_requested: boolean;
  status: string;
  message: string;
}> {
  const response = await api.post(`/trip/sessions/${sessionId}/cancel`);
  return response.data;
}

export async function steerAgentSession(
  sessionId: string,
  message: string,
): Promise<{ session_id: string; accepted: boolean; message: string }> {
  const response = await api.post(`/trip/sessions/${sessionId}/steer`, {
    message,
  });
  return response.data;
}

export async function confirmAgentTool(
  sessionId: string,
  toolCallId: string,
  approved: boolean,
): Promise<{
  session_id: string;
  tool_call_id: string;
  approved: boolean;
  message: string;
}> {
  const response = await api.post(`/trip/sessions/${sessionId}/confirm_tool`, {
    tool_call_id: toolCallId,
    approved,
  });
  return response.data;
}

export async function editTrip(payload: TripEditPayload): Promise<Itinerary> {
  const response = await api.post<Itinerary>("/trip/edit", payload);
  return response.data;
}

export async function saveTrip(itinerary: Itinerary): Promise<TripSaveResponse> {
  const response = await api.post<TripSaveResponse>("/trip/save", {
    trip_id: itinerary.trip_id,
    itinerary,
    user_id: "frontend_demo_user",
  });
  return response.data;
}

export async function listTrips(): Promise<TripListResponse> {
  const response = await api.get<TripListResponse>("/trip");
  return response.data;
}

export async function getTripDetail(tripId: string): Promise<TripDetailResponse> {
  const response = await api.get<TripDetailResponse>(`/trip/${tripId}`);
  return response.data;
}

export async function deleteTrip(tripId: string): Promise<void> {
  await api.delete(`/trip/${tripId}`);
}

export async function fetchWeatherForecast(city: string): Promise<WeatherForecastResponse> {
  const response = await api.get<WeatherForecastResponse>("/weather/forecast", {
    params: { city },
  });
  return response.data;
}

export function getMarkdownExportUrl(tripId: string): string {
  return `${API_BASE_URL}/export/${encodeURIComponent(tripId)}/markdown`;
}

export function getPdfExportUrl(tripId: string): string {
  return `${API_BASE_URL}/export/${encodeURIComponent(tripId)}/pdf`;
}

export default api;
