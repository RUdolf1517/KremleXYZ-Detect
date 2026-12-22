import React from 'react'
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { KremleChallenge, KremleOverlay, useKremle } from '../index'

const challenge = {
  token: 'first',
  questions: [{ q: '2 + 2?', opts: ['4', '5'] }],
  expires_in: 60,
  max_errors: 0,
  sources: [{ name: 'bank', url: '/bank' }],
  attribution: 'bank',
}

function response(body: unknown, status = 200): Response {
  return { ok: status < 400, status, json: async () => body } as Response
}

function answer() {
  fireEvent.click(screen.getByLabelText('4'))
  fireEvent.click(screen.getByText('[ отправить ]'))
}

afterEach(() => vi.unstubAllGlobals())

it.each([
  ['challenge', 503], ['overlay', 503], ['challenge', 200], ['overlay', 200],
] as const)('%s допускает повтор загрузки после ответа %i без logout', async (mode, status) => {
  const send = vi.fn<typeof fetch>()
    .mockResolvedValueOnce(response({ questions: [] }, status))
    .mockResolvedValueOnce(response(challenge))
  render(mode === 'overlay'
    ? <KremleOverlay open fetchImpl={send} />
    : <KremleChallenge fetchImpl={send} />)
  const retry = await screen.findByRole('button', { name: /повторить загрузку/ })
  expect(screen.queryByText('[ отправить ]')).toBeNull()
  fireEvent.click(retry)
  expect(await screen.findByLabelText('4')).toBeTruthy()
  expect(send.mock.calls.map(([url]) => url)).toEqual(['/kremle/challenge', '/kremle/challenge'])
})

it.each([true, false])('fetchImpl обслуживает весь цикл при open=%s', async (forced) => {
  vi.stubGlobal('fetch', undefined)
  const send = vi.fn<typeof fetch>(async url => {
    if (url === '/status') return response({ pending: true })
    if (url === '/challenge') return response(challenge)
    if (url === '/verify') return response({ passed: false, total: 1, errors: 1 })
    return response({})
  })
  render(<KremleOverlay open={forced ? true : undefined} fetchImpl={send}
    statusUrl="/status" challengeUrl="/challenge" verifyUrl="/verify" logoutUrl="/logout" />)
  await screen.findByLabelText('4')
  answer()
  fireEvent.click(await screen.findByRole('button', { name: /попробовать снова/ }))
  await screen.findByLabelText('4')
  expect(send.mock.calls.map(([url]) => url)).toEqual([
    ...(forced ? [] : ['/status']), '/challenge', '/verify', '/logout', '/challenge',
  ])
  expect(send.mock.calls.every(([, init]) => init?.credentials === 'include')).toBe(true)
})

it.each([true, false, undefined])('навигация при reloadOnPass=%s', async (reloadOnPass) => {
  const original = window.location
  const reload = vi.fn()
  const onPass = vi.fn()
  const onSolved = vi.fn()
  const send = vi.fn<typeof fetch>()
    .mockResolvedValueOnce(response(challenge))
    .mockResolvedValueOnce(response({ passed: true, errors: 0, total: 1, redirect: '/destination' }))
  Object.defineProperty(window, 'location', {
    configurable: true, value: { href: '/original', reload },
  })
  try {
    render(reloadOnPass === undefined
      ? <KremleChallenge fetchImpl={send} onPass={onPass} />
      : <KremleOverlay open fetchImpl={send} onPass={onPass} onSolved={onSolved} reloadOnPass={reloadOnPass} />)
    await screen.findByLabelText('4')
    answer()
    await waitFor(() => expect(onPass).toHaveBeenCalledTimes(1))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(onSolved).toHaveBeenCalledTimes(reloadOnPass === undefined ? 0 : 1)
    expect(reload).toHaveBeenCalledTimes(reloadOnPass ? 1 : 0)
    expect(window.location.href).toBe(reloadOnPass === undefined ? '/destination' : '/original')
  } finally {
    Object.defineProperty(window, 'location', { configurable: true, value: original })
  }
})

it('reload сбрасывает старую выдачу и блокирует сохранённый submit', async () => {
  const send = vi.fn<typeof fetch>()
    .mockResolvedValueOnce(response(challenge))
    .mockResolvedValueOnce(response({}, 503))
  const { result } = renderHook(() => useKremle({ fetchImpl: send }))
  await waitFor(() => expect(result.current.token).toBe('first'))
  act(() => result.current.setAnswer(0, 0))
  const stale = result.current.submit
  await act(async () => { await result.current.reload() })
  expect(result.current).toMatchObject({
    questions: [], answers: {}, token: '', sources: [], attribution: '',
    maxErrors: undefined, expiresAt: null, error: 'HTTP 503', result: null,
  })
  expect(await stale()).toBeNull()
  expect(await result.current.submit()).toBeNull()
  expect(send).toHaveBeenCalledTimes(2)
})

it('поздний ответ не заменяет новое задание', async () => {
  let complete!: (response: Response) => void
  const send = vi.fn<typeof fetch>()
    .mockReturnValueOnce(new Promise(resolve => { complete = resolve }))
    .mockResolvedValueOnce(response({ ...challenge, token: 'second' }))
  const { result } = renderHook(() => useKremle({ fetchImpl: send }))
  await act(async () => { await result.current.reload() })
  act(() => result.current.setAnswer(0, 1))
  await act(async () => { complete(response(challenge)) })
  expect(result.current.token).toBe('second')
  expect(result.current.answers).toEqual({ 0: 1 })
})

it.each([true, false])('stale failure before new response: %s', async first => {
  let finish!: (response: Response) => void
  let next!: (response: Response) => void
  const send = vi.fn<typeof fetch>()
    .mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    .mockReturnValueOnce(new Promise(resolve => { next = resolve }))
  const { result } = renderHook(() => useKremle({ fetchImpl: send }))
  act(() => { void result.current.reload() })
  if (first) {
    await act(async () => { finish(response({}, 500)) })
    expect(result.current.loading).toBe(true)
  }
  await act(async () => { next(response(challenge)) })
  act(() => result.current.setAnswer(0, 1))
  if (!first) await act(async () => { finish(response({}, 500)) })
  expect(result.current).toMatchObject({ error: null, token: 'first', answers: { 0: 1 }, loading: false })
})

it('keeps radio groups independent after rerenders', async () => {
  const send = vi.fn<typeof fetch>().mockResolvedValue(response(challenge))
  const pair = <><KremleChallenge fetchImpl={send} /><KremleChallenge fetchImpl={send} /></>
  const { rerender } = render(pair)
  await waitFor(() => expect(screen.getAllByLabelText('4')).toHaveLength(2))
  for (const input of screen.getAllByLabelText('4')) fireEvent.click(input)
  rerender(pair)
  expect(screen.getAllByRole('radio', { checked: true })).toHaveLength(2)
  for (const button of screen.getAllByText('[ отправить ]')) fireEvent.click(button)
  await waitFor(() => expect(send).toHaveBeenCalledTimes(4))
  for (const [, init] of send.mock.calls.slice(2)) expect(JSON.parse(String(init?.body)).answers).toEqual({ 0: 0 })
})

it.each(['/', ''])('uses server routes with suffix "%s"', async suffix => {
  const send = vi.fn<typeof fetch>()
    .mockResolvedValueOnce(response({ pending: true, challenge_url: '/app/challenge' + suffix }))
    .mockResolvedValueOnce(response({ ...challenge, verify_url: '/app/verify' + suffix }))
    .mockResolvedValueOnce(response({ passed: false, errors: 1, total: 1 }))
    .mockResolvedValueOnce(response({})).mockResolvedValueOnce(response(challenge))
  render(<KremleOverlay fetchImpl={send} />)
  await screen.findByLabelText('4')
  answer()
  fireEvent.click(await screen.findByRole('button', { name: /попробовать снова/ }))
  await screen.findByLabelText('4')
  await waitFor(() => expect(send.mock.calls.map(([url]) => url)).toEqual(['/kremle/status',
    ...['challenge', 'verify', 'logout', 'challenge'].map(path => '/app/' + path + suffix)]))
})
