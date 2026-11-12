import { useQuery } from '@tanstack/react-query'

import { getMe } from '../api/auth'
import { queryKeys } from '../api/queryKeys'
import { useAuth } from './authContext'

/** The signed-in user's account; fetched once per session. */
export function useMe() {
  const { session } = useAuth()
  return useQuery({
    queryKey: queryKeys.me,
    queryFn: ({ signal }) => getMe(signal),
    enabled: session !== null,
    staleTime: Infinity,
  })
}
