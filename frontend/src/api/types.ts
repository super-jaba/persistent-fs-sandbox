import type { components } from './schema'

type Schemas = components['schemas']

export type TokenResponse = Schemas['TokenResponse']
export type User = Schemas['UserResponse']
export type Workspace = Schemas['WorkspaceResponse']
export type FileEntry = Schemas['FileEntryResponse']
export type SignedUrl = Schemas['SignedUrlResponse']
export type Conversation = Schemas['ConversationResponse']
export type Message = Schemas['MessageResponse']
export type Turn = Schemas['TurnResponse']
