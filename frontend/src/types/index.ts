export interface TripRequestPayload {
  destination: string;
  start_date: string;
  end_date: string;
  travelers: number;
  budget: number;
  preferences: string[];
  pace?: string | null;
  dietary_preferences: string[];
  hotel_level?: string | null;
  intercity_mode?: string | null;
  local_transport?: string | null;
  special_notes?: string | null;
}

export interface TripEditPayload {
  trip_id: string;
  current_itinerary: Itinerary;
  user_instruction: string;
  edit_scope?: string | null;
  preserve_constraints: string[];
}

export interface SpotItem {
  name: string;
  start_time?: string | null;
  end_time?: string | null;
  description?: string | null;
  estimated_cost?: number;
  location?: string | null;
  image_url?: string | null;
  address?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  poi_id?: string | null;
}

export interface MealItem {
  name: string;
  meal_type: string;
  estimated_cost?: number;
  notes?: string | null;
  address?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  poi_id?: string | null;
  image_url?: string | null;
}

export interface HotelItem {
  name: string;
  level?: string | null;
  estimated_cost?: number;
  location?: string | null;
  address?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  poi_id?: string | null;
  image_url?: string | null;
}

export interface TransportItem {
  mode: string;
  from_place?: string | null;
  to_place?: string | null;
  estimated_cost?: number;
  duration?: string | null;
  distance_km?: number | null;
  estimated_minutes?: number | null;
}

export interface DayPlan {
  day_index: number;
  date?: string | null;
  theme?: string | null;
  spots: SpotItem[];
  meals: MealItem[];
  hotel?: HotelItem | null;
  transport: TransportItem[];
  notes: string[];
}

export interface BudgetBreakdown {
  transport: number;
  hotel: number;
  meals: number;
  tickets: number;
  other: number;
  total: number;
}

export interface TokenUsage {
  rewrite_prompt_tokens?: number;
  rewrite_completion_tokens?: number;
  embedding_prompt_tokens?: number;
  embedding_completion_tokens?: number;
  planner_prompt_tokens?: number;
  planner_completion_tokens?: number;
  rerank_prompt_tokens?: number;
  rerank_completion_tokens?: number;
}

export interface Itinerary {
  trip_id: string;
  destination: string;
  summary: string;
  days: DayPlan[];
  estimated_budget: number;
  budget_breakdown: BudgetBreakdown;
  tips: string[];
  source_notes: string[];
  token_usage?: TokenUsage | null;
  session_id?: string | null;
}

export type AgentEventType =
  | "session_start"
  | "turn_start"
  | "turn_end"
  | "tool_execution_start"
  | "tool_execution_end"
  | "submit_rejected"
  | "submit_accepted"
  | "enrich_progress"
  | "tool_confirm_required"
  | "tool_denied"
  | "steer_received"
  | "context_compacted"
  | "phase_start"
  | "phase_end"
  | "verify_retry"
  | "session_end"
  | "error";

export interface AgentEvent {
  type: AgentEventType;
  timestamp: number;
  iteration?: number | null;
  tool_name?: string | null;
  tool_call_id?: string | null;
  args_summary?: string | null;
  result_summary?: string | null;
  ok?: boolean | null;
  latency_ms?: number | null;
  reason?: string | null;
  data?: Record<string, unknown>;
}

export interface AgentSessionResponse {
  session_id: string;
  kind: string;
  status: "running" | "completed" | "failed" | "cancelled";
  destination?: string | null;
  trip_id?: string | null;
  request: Record<string, unknown>;
  events: AgentEvent[];
  token_usage?: Record<string, unknown> | null;
  iterations: number;
  error_message?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export type StreamChannelMessage =
  | {
      channel: "meta";
      session_id: string;
      kind: string;
      destination: string;
    }
  | {
      channel: "agent_event";
      session_id: string;
      event: AgentEvent;
    }
  | {
      channel: "itinerary";
      session_id: string;
      itinerary: Itinerary;
    }
  | {
      channel: "error";
      session_id?: string;
      code: string;
      message: string;
      detail?: unknown;
    }
  | {
      channel: "done";
      session_id?: string;
    };

export interface TripSaveResponse {
  message: string;
  trip_id: string;
}

export interface TripSummaryItem {
  trip_id: string;
  destination: string;
  summary: string;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface TripListResponse {
  total: number;
  items: TripSummaryItem[];
}

export interface TripDetailResponse {
  trip_id: string;
  itinerary: Itinerary;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface WeatherForecastDay {
  date?: string | null;
  week?: string | null;
  day_weather?: string | null;
  night_weather?: string | null;
  day_temp?: string | null;
  night_temp?: string | null;
  day_wind?: string | null;
  night_wind?: string | null;
}

export interface WeatherForecastResponse {
  city: string;
  province?: string | null;
  adcode?: string | null;
  report_time?: string | null;
  days: WeatherForecastDay[];
}
