import { useCallback, useEffect, useRef, useState } from 'react'
import { localRoute } from './route'
import { collectFingerprint } from './fingerprint'
import type {
  HoneypotValues,
  KremleChallengeData,
  KremleQuestion,
  KremleResult,
  KremleSource,
  UseKremleOptions,
  UseKremleReturn,
} from './types'

function deriveLogoutUrl(verifyUrl: string): string {
  return verifyUrl.replace(/\/verify(\/?)(?=[?#]|$)/, '/logout$1')
}

/**
 * Хук капчи: загрузка вопросов, ответы, отправка.
 *
 * Пример:
 *   const { questions, setAnswer, submit, result } = useKremle()
 */
export function useKremle({
  fetchImpl,
  challengeUrl = '/kremle/challenge',
  verifyUrl: explicitVerifyUrl,
  logoutUrl,
  autoReloadOnExpired = true,
  fingerprint: fingerprintFn,
}: UseKremleOptions = {}): UseKremleReturn {
  const [questions, setQuestions] = useState<KremleQuestion[]>([])
  const [sources, setSources] = useState<KremleSource[]>([])
  const [attribution, setAttribution] = useState<string>('')
  const [token, setToken] = useState<string>('')
  const [maxErrors, setMaxErrors] = useState<number | undefined>(undefined)
  const [expiresAt, setExpiresAt] = useState<number | null>(null)
  const [answers, setAnswers] = useState<Record<string, number>>({})
  const [loading, setLoading] = useState<boolean>(false)
  const [submitting, setSubmitting] = useState<boolean>(false)
  const [result, setResult] = useState<KremleResult | null>(null)
  const [error, setError] = useState<string | null>(null)

  const [route, setRoute] = useState<string | undefined>(undefined)
  const verifyUrl = explicitVerifyUrl ?? route ?? '/kremle/verify'
  const generation = useRef(0)
  const activeToken = useRef('')
  const transport = useRef(fetchImpl)
  useEffect(() => {
    transport.current = fetchImpl
  }, [fetchImpl])

  const request = useCallback((url: string, init: RequestInit) => {
    const send = transport.current ?? globalThis.fetch
    if (!send) throw new Error('fetch недоступен')
    return send(url, init)
  }, [])

  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      generation.current++
      activeToken.current = ''
    }
  }, [])

  const load = useCallback(async () => {
    const current = ++generation.current
    activeToken.current = ''
    setLoading(true)
    setSubmitting(false)
    setQuestions([])
    setAnswers({})
    setSources([])
    setAttribution('')
    setMaxErrors(undefined)
    setExpiresAt(null)
    setToken('')
    setError(null)
    setResult(null)
    try {
      const res = await request(challengeUrl, {
        credentials: 'include',
        headers: { Accept: 'application/json' },
      })
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      const data = (await res.json()) as KremleChallengeData
      if (!mounted.current || generation.current !== current) return
      if (!Array.isArray(data?.questions) || !data.questions.length || !data.token) {
        throw new Error('Нет доступных вопросов')
      }
      setRoute(localRoute(data.verify_url))
      activeToken.current = data.token
      setQuestions(data.questions)
      setSources(data.sources ?? [])
      setAttribution(data.attribution ?? '')
      setToken(data.token)
      setMaxErrors(typeof data.max_errors === 'number' ? data.max_errors : undefined)
      setExpiresAt(
        typeof data.expires_in === 'number' ? Date.now() + data.expires_in * 1000 : null,
      )
    } catch (e: unknown) {
      if (!mounted.current || generation.current !== current) return
      setError(e instanceof Error ? e.message : 'Failed to load challenge')
    } finally {
      if (mounted.current && generation.current === current) setLoading(false)
    }
  }, [challengeUrl, request])

  useEffect(() => {
    void load()
  }, [load])

  const setAnswer = useCallback((questionIndex: number, optionIndex: number) => {
    setAnswers((prev) => ({ ...prev, [String(questionIndex)]: optionIndex }))
  }, [])

  const submit = useCallback(
    async (honeypot: HoneypotValues = {}): Promise<KremleResult | null> => {
      if (!token || token !== activeToken.current) return null
      const current = generation.current
      setSubmitting(true)
      setError(null)
      try {
        const fingerprint = (fingerprintFn ?? collectFingerprint)(honeypot)
        const res = await request(verifyUrl, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ token, answers, fingerprint }),
        })
        const data = (await res.json()) as KremleResult
        if (!mounted.current || generation.current !== current) return null
        setResult(data)

        if (data.error === 'invalid_token' && autoReloadOnExpired) {
          // Токен одноразовый и живёт 15 минут — берём новый челлендж
          await load()
        }
        return data
      } catch (e: unknown) {
        if (!mounted.current || generation.current !== current) return null
        setError(e instanceof Error ? e.message : 'Failed to submit')
        return null
      } finally {
        if (mounted.current && generation.current === current) setSubmitting(false)
      }
    },
    [token, answers, verifyUrl, autoReloadOnExpired, fingerprintFn, load, request],
  )

  const retry = useCallback(async () => {
    const current = ++generation.current
    activeToken.current = ''
    const url = logoutUrl ?? deriveLogoutUrl(verifyUrl)
    try {
      await request(url, { method: 'POST', credentials: 'include' })
    } catch {
      // logout недоступен — всё равно пробуем новый челлендж
    }
    if (mounted.current && current === generation.current) await load()
  }, [logoutUrl, verifyUrl, load, request])

  const allAnswered =
    questions.length > 0 && questions.every((_, i) => answers[String(i)] !== undefined)

  return {
    questions,
    sources,
    attribution,
    token,
    answers,
    setAnswer,
    submit,
    reload: load,
    retry,
    loading,
    submitting,
    result,
    error,
    allAnswered,
    maxErrors,
    expiresAt,
  }
}
