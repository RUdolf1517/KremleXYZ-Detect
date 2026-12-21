import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { guardOverlay, mount } from '../src/index.js'
import { createServer } from './server.js'

let host, server, widget

beforeEach(() => {
  vi.useFakeTimers()
  host = document.createElement('div')
  document.body.appendChild(host)
  server = createServer({ expiresIn: 2 })
})

afterEach(() => {
  widget?.destroy()
  host.remove()
  vi.useRealTimers()
})

async function start(options = {}) {
  widget = mount(host, { fetch: server.fetchImpl, ...options })
  await vi.advanceTimersByTimeAsync(0)
}

function answer() {
  const radios = host.querySelectorAll('input[type=radio]')
  radios[0].click()
  radios[4].click()
}

it.each([429, 503, 'offline'])('после истечения и ошибки %s ждёт ручной повтор', async (status) => {
  const fetch = vi.fn(server.fetchImpl)
  await start({ fetch })
  if (status === 'offline') fetch.mockRejectedValueOnce(new Error('offline'))
  else fetch.mockResolvedValueOnce({ ok: false, status })
  await vi.advanceTimersByTimeAsync(12000)
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(widget.getState().expiresAt).toBeNull()
  expect(widget.getState().token).toBe('')
  host.querySelector('button').click()
  await vi.advanceTimersByTimeAsync(0)
  expect(widget.getState().token).toBe('token-2')
})

it.each([[true, false], [false, false], [true, true], [false, true]])(
  'сохраняет фокус и узел при showTimer=%s и overlay=%s',
  async (showTimer, overlay) => {
    if (overlay) {
      widget = guardOverlay({ autoCheck: false, fetch: server.fetchImpl, widgetOptions: { showTimer } })
      widget.open()
      await vi.advanceTimersByTimeAsync(0)
    } else await start({ showTimer })
    const radio = document.querySelector('input[type=radio]')
    radio.focus()
    radio.click()
    await vi.advanceTimersByTimeAsync(1000)
    expect(document.activeElement).toBe(radio)
    expect(document.querySelector('input[type=radio]')).toBe(radio)
    expect(radio.checked).toBe(true)
    expect(document.body.textContent.includes('осталось')).toBe(showTimer)
  },
)

it.each([true, false])('после passed=%s запрещает повторную отправку до retry', async (passed) => {
  if (!passed) server.config.verifyAnswers = { 0: 1, 1: 1 }
  await start()
  answer()
  await widget.submit()
  expect(widget.getState().result.passed).toBe(passed)
  expect(host.querySelector('.kremle-submit')).toBeNull()
  await widget.submit()
  await vi.advanceTimersByTimeAsync(10000)
  expect(server.calls.verify).toHaveLength(1)
  expect(server.calls.challenge).toBe(1)
  expect(host.querySelector('.kremle-result')).toBeTruthy()
  host.querySelector('.kremle-retry').click()
  await vi.advanceTimersByTimeAsync(0)
  expect(widget.getState().token).toBe('token-2')
  expect(widget.getState().answers).toEqual({})
})

it('после ошибки fingerprint сохраняет ответы и разрешает новую попытку', async () => {
  const fingerprint = vi.fn(() => ({})).mockImplementationOnce(() => { throw new Error('test') })
  const onError = vi.fn()
  await start({ fingerprint, onError })
  answer()
  await widget.submit()
  expect(server.calls.verify).toHaveLength(0)
  expect(onError).toHaveBeenCalledTimes(1)
  expect(widget.getState().submitting).toBe(false)
  expect(host.querySelector('.kremle-submit').disabled).toBe(false)
  await widget.submit()
  expect(server.calls.verify).toHaveLength(1)
  expect(widget.getState().result.passed).toBe(true)
})

it('сбой проверки допускает повтор с теми же ответами', async () => {
  const fetch = vi.fn(server.fetchImpl)
  await start({ fetch })
  answer()
  fetch.mockRejectedValueOnce(new Error('offline'))
  await widget.submit()
  expect(widget.getState().result).toBeNull()
  expect(widget.getState().answers).toEqual({ 0: 0, 1: 0 })
  await widget.submit()
  expect(widget.getState().result.passed).toBe(true)
})
