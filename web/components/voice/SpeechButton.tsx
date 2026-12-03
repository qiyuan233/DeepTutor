'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { Loader2, Play, Square, Volume2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import Tooltip from '@/shared/ui/Tooltip'
import { apiFetch, apiUrl } from '@/lib/api'
import { notify } from '@/lib/notifications'
import { useVoiceAutoplay } from '@/hooks/useVoiceAutoplay'
import { SPEECH_PLAYBACK_FAILURE_MESSAGE, SPEECH_TIMEOUT_MESSAGE } from '@/lib/voice-settings'

// Speaker button: synthesizes this one reply and plays it. Auto-play of later
// replies is a Settings preference (`autoPlayFresh`), not a first-click prompt.
let activePlayback: { owner: object; stop: () => void } | null = null
// 50 ms of playable unsigned 8-bit PCM silence; an empty WAV cannot unlock playback.
const SILENT_UNLOCK_WAV =
  'data:audio/wav;base64,UklGRrQBAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YZABAACAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICA'

async function ttsErrorMessage(resp: Response): Promise<string> {
  try {
    const body = (await resp.json()) as { detail?: unknown }
    if (typeof body.detail === 'string' && body.detail.trim()) return body.detail
    if (Array.isArray(body.detail)) {
      const first = body.detail[0] as { msg?: string } | undefined
      if (typeof first?.msg === 'string' && first.msg.trim()) return first.msg
    }
  } catch {
    /* non-JSON error body */
  }
  return ''
}

// Keep each provider call short. This avoids the Next proxy's request window
// for long replies and lets the first sentence start before later ones finish.
const MAX_SEGMENT_CHARS = 120
const MAX_CJK_SEGMENT_CHARS = 60
const MAX_TOTAL_CHARS = 4000
const CJK_PATTERN = /[㐀-鿿]/

function splitLanguageRuns(text: string): string[] {
  const pieces = text.match(/[㐀-鿿]+|[^㐀-鿿]+/g) ?? [text]
  const runs: string[] = []
  let prefix = ''
  for (const piece of pieces) {
    const isChinese = CJK_PATTERN.test(piece)
    const isEnglish = /[A-Za-z]/.test(piece)
    if (!isChinese && !isEnglish) {
      if (runs.length) runs[runs.length - 1] += piece
      else prefix += piece
      continue
    }
    const value = piece.trim()
    if (!value) continue
    const combined = (prefix + value).trim()
    prefix = ''
    const last = runs[runs.length - 1]
    if (last && CJK_PATTERN.test(last) === isChinese) runs[runs.length - 1] += ` ${combined}`
    else runs.push(combined)
  }
  if (prefix && runs.length) runs[0] = `${prefix.trim()} ${runs[0]}`.trim()
  return runs.map((value) => value.trim()).filter(Boolean)
}

function splitSpeechText(text: string): string[] {
  const normalized = text.replace(/\s+/g, ' ').trim()
  if (!normalized) return []
  const sentences =
    normalized.match(/[^.!?。！？]+[.!?。！？]+|[^.!?。！？]+$/g) ?? [normalized]
  const chunks: string[] = []
  const push = (value: string, limit: number) => {
    const valueTrimmed = value.trim()
    if (!valueTrimmed) return
    if (valueTrimmed.length <= limit) {
      chunks.push(valueTrimmed)
      return
    }
    // Long runs: prefer clause boundaries, then hard-wrap as a last resort.
    const clauses = valueTrimmed.match(/[^,，;；、:：]+[,，;；、:：]?/g) ?? [valueTrimmed]
    let buffer = ''
    for (const clause of clauses) {
      if (clause.length > limit) {
        if (buffer) {
          chunks.push(buffer)
          buffer = ''
        }
        for (let index = 0; index < clause.length; index += limit) {
          chunks.push(clause.slice(index, index + limit))
        }
      } else if ((buffer + clause).length > limit) {
        if (buffer) chunks.push(buffer)
        buffer = clause
      } else {
        buffer += clause
      }
    }
    if (buffer) chunks.push(buffer)
  }

  for (const sentence of sentences) {
    for (const run of splitLanguageRuns(sentence)) {
      push(run, CJK_PATTERN.test(run) ? MAX_CJK_SEGMENT_CHARS : MAX_SEGMENT_CHARS)
    }
  }

  const limited: string[] = []
  let total = 0
  for (const chunk of chunks) {
    if (total >= MAX_TOTAL_CHARS) break
    limited.push(chunk)
    total += chunk.length
  }
  return limited
}

export function PlayAudioButton({
  content,
  conversationKey,
  autoPlayFresh,
  selection = false,
  playbackRate = 1,
  className,
}: {
  content: string
  conversationKey?: string
  autoPlayFresh: boolean
  playbackRate?: number
  selection?: boolean
  className?: string
}) {
  const { t } = useTranslation()
  const { autoplayEnabled } = useVoiceAutoplay(conversationKey)
  const [state, setState] = useState<'idle' | 'loading' | 'playing'>('idle')
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const rateRef = useRef(playbackRate)
  useEffect(() => {
    rateRef.current = playbackRate
    if (audioRef.current) audioRef.current.playbackRate = playbackRate
  }, [playbackRate])
  const blobUrlsRef = useRef<Set<string>>(new Set())
  const abortRef = useRef<AbortController | null>(null)
  const genRef = useRef(0)
  const autoPlayedRef = useRef(false)
  const playbackOwnerRef = useRef<object>({})

  const cleanup = useCallback(() => {
    abortRef.current?.abort()
    abortRef.current = null
    if (audioRef.current) {
      audioRef.current.pause()
      // Drop the source before releasing the element so the browser aborts any
      // in-flight request and the backend can stop synthesizing.
      audioRef.current.removeAttribute('src')
      audioRef.current.load()
      audioRef.current = null
    }
    for (const url of blobUrlsRef.current) URL.revokeObjectURL(url)
    blobUrlsRef.current.clear()
  }, [])

  const stop = useCallback(() => {
    genRef.current += 1
    cleanup()
    setState('idle')
    if (activePlayback?.owner === playbackOwnerRef.current) activePlayback = null
  }, [cleanup])

  const play = useCallback(async () => {
    activePlayback?.stop()
    const gen = ++genRef.current
    abortRef.current?.abort()
    const ac = new AbortController()
    abortRef.current = ac
    activePlayback = { owner: playbackOwnerRef.current, stop }
    setState('loading')

    // WebKit evaluates media playback eligibility when play() is called. Keep
    // this element unlocked in the click task, then swap in the first sentence.
    const audio = new Audio(SILENT_UNLOCK_WAV)
    audioRef.current = audio
    void Promise.resolve(audio.play()).catch(() => {
      /* Unlocking playback can fail on clients that already permit it. */
    })

    const segments = splitSpeechText(content)
    if (!segments.length) {
      stop()
      return
    }

    const fetchSegment = async (index: number): Promise<Blob> => {
      if (gen !== genRef.current) throw new DOMException('Aborted', 'AbortError')
      const prep = await apiFetch(apiUrl('/api/voice/tts/stream'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: segments[index] }),
        signal: ac.signal,
      })
      if (gen !== genRef.current) throw new DOMException('Aborted', 'AbortError')
      if (!prep.ok) {
        const detail = await ttsErrorMessage(prep)
        throw new Error(
          detail ||
            (prep.status === 504 ? t(SPEECH_TIMEOUT_MESSAGE) : t(SPEECH_PLAYBACK_FAILURE_MESSAGE))
        )
      }
      const prepared = (await prep.json().catch(() => null)) as { token?: unknown } | null
      const token = typeof prepared?.token === 'string' ? prepared.token : ''
      if (!token) throw new Error('Speech stream token missing')
      const response = await apiFetch(
        apiUrl(`/api/voice/tts/stream/${encodeURIComponent(token)}`),
        { signal: ac.signal }
      )
      if (gen !== genRef.current) throw new DOMException('Aborted', 'AbortError')
      if (!response.ok) throw new Error(t(SPEECH_PLAYBACK_FAILURE_MESSAGE))
      return await response.blob()
    }

    const playBlob = (blob: Blob): Promise<void> =>
      new Promise<void>((resolve, reject) => {
        const objectUrl = URL.createObjectURL(blob)
        blobUrlsRef.current.add(objectUrl)
        let settled = false
        const finish = (error?: Error) => {
          if (settled) return
          settled = true
          audio.removeEventListener('ended', onEnded)
          audio.removeEventListener('error', onError)
          URL.revokeObjectURL(objectUrl)
          blobUrlsRef.current.delete(objectUrl)
          if (error) reject(error)
          else resolve()
        }
        const onEnded = () => finish()
        const onError = () => finish(new Error(t(SPEECH_PLAYBACK_FAILURE_MESSAGE)))
        audio.addEventListener('ended', onEnded, { once: true })
        audio.addEventListener('error', onError, { once: true })
        audio.src = objectUrl
        audio.load()
        audio.playbackRate = rateRef.current
        audio.play().then(
          () => {
            if (gen !== genRef.current) {
              audio.pause()
              finish()
              return
            }
            setState('playing')
          },
          () => finish(new Error(t(SPEECH_PLAYBACK_FAILURE_MESSAGE)))
        )
      })

    try {
      // Request sentence 0 immediately, then prefetch one sentence while the
      // current one plays. This keeps the first sound fast without asking the
      // proxy to hold a request open for the entire answer.
      const queued = new Map<number, Promise<Blob>>()
      queued.set(0, fetchSegment(0))
      for (let index = 0; index < segments.length; index += 1) {
        const blob = await queued.get(index)
        if (!blob) throw new Error('Speech segment missing')
        if (gen !== genRef.current) return
        if (index + 1 < segments.length) {
          const next = fetchSegment(index + 1)
          next.catch(() => {
            /* The awaited copy below reports the failure. */
          })
          queued.set(index + 1, next)
        }
        await playBlob(blob)
        if (gen !== genRef.current) return
      }
      if (gen === genRef.current) {
        setState('idle')
        cleanup()
        if (activePlayback?.owner === playbackOwnerRef.current) activePlayback = null
      }
    } catch (err) {
      if (gen !== genRef.current) return
      if (err instanceof Error && err.name === 'AbortError') return
      notify(err instanceof Error && err.message ? err.message : t(SPEECH_PLAYBACK_FAILURE_MESSAGE), {
        tone: 'error',
      })
      stop()
    }
  }, [cleanup, content, stop, t])

  const handleClick = useCallback(() => {
    if (state === 'playing' || state === 'loading') {
      stop()
      return
    }
    void play()
  }, [play, state, stop])

  // Auto-play a freshly-generated reply when Settings auto-play is on.
  useEffect(() => {
    if (!autoPlayFresh || !autoplayEnabled) return
    if (autoPlayedRef.current) return
    if (!content.trim()) return
    autoPlayedRef.current = true
    const id = window.setTimeout(() => void play(), 0)
    return () => window.clearTimeout(id)
  }, [autoPlayFresh, autoplayEnabled, content, play])

  useEffect(
    () => () => {
      genRef.current += 1
      cleanup()
      if (activePlayback?.owner === playbackOwnerRef.current) activePlayback = null
    },
    [cleanup]
  )

  return (
    <div className={`relative inline-flex ${selection ? 'h-full' : ''}`}>
      <Tooltip
        label={state !== 'idle' ? t('Stop') : t(selection ? 'Read aloud' : 'Play aloud')}
        side="top"
      >
        <button
          type="button"
          onClick={handleClick}
          aria-label={state !== 'idle' ? t('Stop') : t(selection ? 'Read aloud' : 'Play aloud')}
          aria-busy={state === 'loading'}
          className={
            className ??
            `inline-flex items-center justify-center rounded-md p-1 transition-colors ${
              state === 'playing'
                ? 'text-[var(--primary)]'
                : 'text-[var(--muted-foreground)] hover:bg-[var(--muted)]/50 hover:text-[var(--foreground)]'
            }`
          }
        >
          {state === 'loading' ? (
            <Loader2 size={15} strokeWidth={1.8} className="animate-spin" />
          ) : state === 'playing' ? (
            <Square size={13} strokeWidth={1.8} className="fill-current" />
          ) : selection ? (
            <Play size={15} strokeWidth={1.8} className="fill-current" />
          ) : (
            <Volume2 size={15} strokeWidth={1.5} />
          )}
        </button>
      </Tooltip>
    </div>
  )
}
