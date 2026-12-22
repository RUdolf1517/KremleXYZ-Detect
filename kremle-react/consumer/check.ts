// Импорт по имени пакета проверяет именно dist/index.d.ts из exports после сборки.
import type { KremleImage, KremleQuestion } from 'kremle-react'

const original: KremleImage = { url: 'https://example.org/a.png' }
const cached: KremleImage = { url: '/kremle/img/abc', remote_url: original.url }
const questions: KremleQuestion[] = [
  { q: 'Старый сервер', opts: ['А', 'Б'], images: [original] },
  { q: 'Свой банк', opts: ['А', 'Б'], source_kind: 'own' },
  { q: 'Портал', opts: ['А', 'Б'], source_kind: 'sdamgia', images: [cached] },
]

for (const question of questions) {
  const source: string | undefined = question.source_kind
  const url: string | undefined = question.images?.[0]?.remote_url
  console.log(source, url)
}
