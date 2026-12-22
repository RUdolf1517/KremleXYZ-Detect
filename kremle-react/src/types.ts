import type { CSSProperties } from 'react'
import type { HoneypotValues, KremleFingerprint } from './fingerprint'

/** Источник вопроса (атрибуция, например «РешуЕГЭ»). */
export interface KremleSource {
  name: string
  url: string
  author?: string
}

/** Рисунок из условия задания (грузится с портала-первоисточника). */
export interface KremleImage {
  url: string
  alt?: string
  /** Исходный адрес рисунка при выдаче из локального кеша. */
  remote_url?: string
}

export interface KremleQuestion {
  q: string
  opts: string[]
  category?: string
  source?: KremleSource
  /** Происхождение вопроса. В старых ответах может отсутствовать. */
  source_kind?: 'own' | 'sdamgia'
  problem_id?: string
  /** Картинки условия: у «Решу ЕГЭ» часть заданий без рисунка не решается */
  images?: KremleImage[]
}

export interface KremleResult {
  passed: boolean
  errors: number
  total: number
  /**
   * Сколько ошибок допускал сервер. Приходит с сервера начиная с 2.9.0;
   * без него компонент показывает только счётчик ошибок.
   */
  max_errors?: number
  redirect?: string | null
  /** `invalid_token` | `rate_limited` | `blacklisted` | `invalid_answers` | `blocked` */
  error?: string
  /** Действие политики, если сервер его прислал */
  action?: string
}

/** Ответ GET /kremle/challenge */
export interface KremleChallengeData {
  questions: KremleQuestion[]
  token: string
  created_at?: number
  /** Срок жизни челленджа в секундах (для обратного отсчёта) */
  expires_in?: number
  /** Допустимое число ошибок — чтобы не угадывать порог на клиенте */
  max_errors?: number
  verify_url?: string
  sources?: KremleSource[]
  attribution?: string
}

export interface UseKremleOptions {
  /** Транспорт для загрузки, проверки и сброса сессии. */
  fetchImpl?: typeof fetch
  /** URL для получения challenge (вопросов). Default: '/kremle/challenge' */
  challengeUrl?: string
  /** URL для отправки ответов. Default: '/kremle/verify' */
  verifyUrl?: string
  /** URL для сброса «капча пройдена». Default: выводится из verifyUrl */
  logoutUrl?: string
  /** Автоматически запрашивать новый challenge, если токен истёк. Default: true */
  autoReloadOnExpired?: boolean
  /** Своя функция фингерпринта (например, с дополнительными сигналами) */
  fingerprint?: (honeypot: HoneypotValues) => KremleFingerprint
}

export interface UseKremleReturn {
  questions: KremleQuestion[]
  sources: KremleSource[]
  attribution: string
  token: string
  answers: Record<string, number>
  /** Установить ответ на вопрос questionIndex: индекс варианта optionIndex */
  setAnswer: (questionIndex: number, optionIndex: number) => void
  /** Отправить ответы на сервер */
  submit: (honeypot?: HoneypotValues) => Promise<KremleResult | null>
  /** Загрузить новый challenge */
  reload: () => Promise<void>
  /** Сбросить серверную сессию и получить новый challenge */
  retry: () => Promise<void>
  loading: boolean
  submitting: boolean
  result: KremleResult | null
  error: string | null
  /** Все вопросы отвечены */
  allAnswered: boolean
  /** Допустимое число ошибок из challenge (undefined у старых серверов) */
  maxErrors?: number
  /** Момент истечения токена (Date.now()-совместимый), если сервер прислал expires_in */
  expiresAt: number | null
}

export interface KremleChallengeProps extends UseKremleOptions {
  /** Перейти по redirect из успешного ответа. По умолчанию true. */
  redirectOnPass?: boolean
  /** Вызывается при успешном прохождении */
  onPass?: (result: KremleResult) => void
  /** Вызывается при провале */
  onFail?: (result: KremleResult) => void
  /** Вызывается при сетевой ошибке */
  onError?: (message: string) => void
  /** CSS-класс для корневого элемента */
  className?: string
  /** Inline-стили для корневого элемента */
  style?: CSSProperties
  /** Текст заголовка. Default: '[ проверка ]' */
  title?: string
  /** Показывать подпись источника вопросов. Default: true */
  showAttribution?: boolean
  /** Скрыть honeypot-поля (не рекомендуется). Default: false */
  disableHoneypot?: boolean
  /** Дополнительный текст под заголовком */
  description?: string
}

export type { HoneypotValues, KremleFingerprint }
