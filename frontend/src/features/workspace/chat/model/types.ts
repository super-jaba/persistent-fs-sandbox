/**
 * Lifecycle of a tool call: 'input' while its arguments stream in, then running, then a
 * result. 'interrupted': the turn stopped before the call returned, so nobody knows
 * whether it ran.
 */
export type ToolStatus = 'input' | 'running' | 'done' | 'error' | 'interrupted'

export interface ToolItem {
  kind: 'tool'
  /** The tool_use id. */
  id: string
  name: string
  /** Arguments as JSON text; may be a prefix while streaming. */
  inputJson: string
  /** Parsed arguments; possibly partial while streaming. */
  input?: unknown
  status: ToolStatus
  result?: string
  truncated?: boolean
}

/** One rendered row of the conversation, from history or (later) the live stream. */
export type ChatItem =
  | { kind: 'user'; id: string; text: string }
  | { kind: 'text'; id: string; text: string; streaming?: boolean }
  | ToolItem
  | { kind: 'compact'; id: string }
  /** An entry too large for the messages API (payload_omitted). */
  | { kind: 'omitted'; id: string }
