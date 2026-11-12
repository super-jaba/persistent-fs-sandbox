import { describe, expect, it } from 'vitest'

import { ApiError, errorMessage } from './client'

describe('errorMessage', () => {
  it('uses a string detail as is', () => {
    expect(errorMessage(new ApiError(401, 'Incorrect username or password.'))).toBe(
      'Incorrect username or password.',
    )
  })

  it('joins validation issues with their field', () => {
    const error = new ApiError(422, [
      { loc: ['body', 'username'], msg: 'Field required', type: 'missing' },
      { loc: ['body'], msg: 'Bad body', type: 'x' },
    ])
    expect(errorMessage(error)).toBe('username: Field required; Bad body')
  })

  it('explains network failures', () => {
    expect(errorMessage(new TypeError('Failed to fetch'))).toMatch(/reach the server/)
  })
})
