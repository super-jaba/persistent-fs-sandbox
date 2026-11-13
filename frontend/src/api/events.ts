// Live events of a turn, as GET /turns/{id}/events sends them. Mirrors
// backend/packages/agent-protocol/src/agent_protocol/events.py (not in OpenAPI).

interface BaseEvent {
  /** Strictly increasing within a turn; the API's own turn_status events carry 0. */
  seq: number
}

export interface TextDeltaEvent extends BaseEvent {
  type: 'text_delta'
  text: string
}

export interface ToolStartEvent extends BaseEvent {
  type: 'tool_start'
  tool_use_id: string
  name: string
}

export interface ToolInputDeltaEvent extends BaseEvent {
  type: 'tool_input_delta'
  tool_use_id: string
  /** The next fragment of the input's JSON. */
  partial_json: string
}

export interface ToolResultEvent extends BaseEvent {
  type: 'tool_result'
  tool_use_id: string
  /** At most 4,000 characters; the full result is in the saved history. */
  content: string
  is_error: boolean
  truncated: boolean
}

export interface TurnStatusEvent extends BaseEvent {
  type: 'turn_status'
  /** `completed` and `failed` end the stream; `stopping` doesn't. */
  status: 'running' | 'stopping' | 'completed' | 'failed'
}

/** The agent went quiet for a while (`responsive: false`), or was heard from again. */
export interface LivenessEvent extends BaseEvent {
  type: 'liveness'
  responsive: boolean
}

export interface GapEvent extends BaseEvent {
  type: 'gap'
  dropped: number
}

export type TurnEvent =
  | TextDeltaEvent
  | ToolStartEvent
  | ToolInputDeltaEvent
  | ToolResultEvent
  | TurnStatusEvent
  | LivenessEvent
  | GapEvent

/** The `data` of one SSE message. */
export interface EventBatch {
  events: TurnEvent[]
}
