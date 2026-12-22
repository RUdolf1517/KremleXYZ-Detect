import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { JSDOM } from 'jsdom'
import { expect, it, vi } from 'vitest'

const html = readFileSync(resolve('..', 'kremle_detect/templates/kremle_captcha.html'), 'utf8')
const data = {
  token: 'test',
  verify_url: '/kremle/verify',
  questions: [{ q: '2 + 2?', opts: ['4', '5'] }],
}

it.each(['offline', 'json', 'malformed', '503'])('повтор после сбоя %s в HTML-капче', async (failure) => {
  const dom = new JSDOM(html.replace('{{ questions_json }}', JSON.stringify(data)), {
    runScripts: 'outside-only',
    url: 'https://example.test/kremle/challenge',
  })
  const { window } = dom
  const { document } = window
  const fetch = vi.fn(async () => ({ status: 200, json: async () => ({ passed: true, redirect: '/' }) }))
  fetch.mockImplementationOnce(async () => {
    if (failure === 'offline') throw new Error('offline')
    if (failure === 'json') return { status: 200, json: async () => JSON.parse('invalid') }
    if (failure === '503') return { status: 503, json: async () => ({ error: 'unavailable' }) }
    return { status: 200, json: async () => ({}) }
  })
  window.fetch = fetch
  const flush = () => new Promise(resolve => setTimeout(resolve, 0))
  try {
    window.eval(document.querySelector('script').textContent)
    document.querySelector('.option').click()
    document.querySelector('#btnNext').click()
    await flush()
    const resend = document.getElementById('resend')
    expect(document.activeElement).toBe(resend)
    expect(document.getElementById('recovery').hidden).toBe(false)
    expect(document.getElementById('restart').disabled).toBe(false)
    resend.click()
    resend.click()
    await flush()
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(fetch.mock.calls[1][1].body).toBe(fetch.mock.calls[0][1].body)
    expect(document.getElementById('rtitle').textContent).toContain('подтверждён')
  } finally {
    window.close()
  }
})

it.each(['/', ''])('HTML retry preserves suffix "%s"', suffix => {
  const payload = { ...data, verify_url: '/app/verify' + suffix }
  const dom = new JSDOM(html.replace('{{ questions_json }}', JSON.stringify(payload)), {
    runScripts: 'outside-only', url: 'https://example.test/app/challenge',
  })
  const { window } = dom
  try {
    window.fetch = vi.fn(() => new Promise(() => {}))
    window.eval(window.document.querySelector('script').textContent)
    window.showResult({ passed: false, total: 1, errors: 1 })
    window.document.querySelector('#ract button').click()
    expect(window.fetch).toHaveBeenCalledWith('/app/logout' + suffix, { method: 'POST' })
  } finally {
    window.close()
  }
})
