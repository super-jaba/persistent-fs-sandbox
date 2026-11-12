/** Every TanStack Query key in one place, so invalidation stays consistent. */
export const queryKeys = {
  me: ['me'] as const,
  workspaces: ['workspaces'] as const,
  conversation: (id: string) => ['conversation', id] as const,
  messages: (conversationId: string) => ['messages', conversationId] as const,
  turn: (id: string) => ['turn', id] as const,
  /** Without `path`: every folder of the workspace (for invalidation). */
  files: (workspaceId: string, path?: string) =>
    path === undefined
      ? (['files', workspaceId] as const)
      : (['files', workspaceId, path] as const),
}
