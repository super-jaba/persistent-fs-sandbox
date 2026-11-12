import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter, useLocation } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { Conversation } from '../../api/types'
import { useEnsureConversation } from './useEnsureConversation'

const createConversation = vi.fn<() => Promise<Conversation>>()
vi.mock('../../api/conversations', () => ({
  createConversation: () => createConversation(),
  getConversation: vi.fn(),
  listAllMessages: vi.fn(),
}))

const CONVERSATION: Conversation = {
  id: '0196f7a1-0b2c-7d4e-8f6a-1b3c5d7e9f02',
  workspace_id: '0196f7a1-0b2a-7c1d-9e3f-5a7b9c1d3e5f',
  created_at: '2026-11-10T17:08:00Z',
  active_turn: null,
}

function setup() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/w/new']}>{children}</MemoryRouter>
    </QueryClientProvider>
  )
  const hook = renderHook(
    () => ({ ensure: useEnsureConversation(null, 'new:abc'), location: useLocation() }),
    { wrapper },
  )
  return { queryClient, hook }
}

describe('useEnsureConversation', () => {
  beforeEach(() => {
    createConversation.mockReset()
  })

  it('creates one conversation for concurrent calls and moves to its URL', async () => {
    let resolve!: (value: Conversation) => void
    createConversation.mockReturnValue(new Promise((r) => (resolve = r)))
    const { queryClient, hook } = setup()

    const first = hook.result.current.ensure()
    const second = hook.result.current.ensure()
    await act(async () => resolve(CONVERSATION))

    await expect(first).resolves.toEqual(CONVERSATION)
    await expect(second).resolves.toEqual(CONVERSATION)
    expect(createConversation).toHaveBeenCalledTimes(1)
    expect(hook.result.current.location.pathname).toBe(`/w/${CONVERSATION.id}`)
    expect(hook.result.current.location.state).toEqual({ instanceKey: 'new:abc' })
    expect(queryClient.getQueryData(['conversation', CONVERSATION.id])).toEqual(CONVERSATION)
  })

  it('tries again after a failed creation', async () => {
    createConversation.mockRejectedValueOnce(new Error('boom')).mockResolvedValueOnce(CONVERSATION)
    const { hook } = setup()

    await act(async () => {
      await expect(hook.result.current.ensure()).rejects.toThrow('boom')
    })
    await act(async () => {
      await expect(hook.result.current.ensure()).resolves.toEqual(CONVERSATION)
    })
    expect(createConversation).toHaveBeenCalledTimes(2)
  })
})
