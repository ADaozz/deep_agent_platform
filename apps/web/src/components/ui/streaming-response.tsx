'use client'

import { Check, Copy, RotateCcw, ThumbsDown, ThumbsUp } from 'lucide-react'
import { AnimatePresence, motion, useReducedMotion, type Transition, type Variants } from 'motion/react'
import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'

import { InlineCitationPill } from '@/components/citation/InlineCitationPill'
import { type CitationRef, webLinkToCitationRef } from '@/components/citation/types'
import { cn } from '@/lib/utils'

export type StreamingResponseStatus = 'streaming' | 'done' | 'stopped'
export type StreamingResponseFeedback = 'up' | 'down' | null

const SPEED = 24
const MAX_CHUNK = 4
// a backlog this many tokens long doubles the pace, so a burst drains fast but never jumps
const CATCH_UP = 12
const SENTENCE_PAUSE_MS = 80
const CLAUSE_PAUSE_MS = 30
const SHARPEN_MS = 220
const DEVELOP_MS = 420
const GLIDE_MS = 180
const STAGGER_MS = 16
const MAX_STAGGER_MS = 60
const COPIED_MS = 1600

const POP: Transition = { type: 'spring', duration: 0.4, bounce: 0.45 }
const SWAP: Transition = { type: 'spring', duration: 0.35, bounce: 0.2 }
const INSTANT: Transition = { duration: 0 }

const rowVariants: Variants = {
    hidden: { opacity: 0 },
    show: { opacity: 1, transition: { staggerChildren: 0.05 } },
}

const itemVariants: Variants = {
    hidden: { opacity: 0, y: 4, filter: 'blur(4px)' },
    show: { opacity: 1, y: 0, filter: 'blur(0px)', transition: SWAP },
}

type Inline =
    | { type: 'text'; text: string }
    | { type: 'strong'; children: Inline[] }
    | { type: 'em'; children: Inline[] }
    | { type: 'code'; text: string }
    | { type: 'link'; href?: string; children: Inline[] }
    | { type: 'citation'; keys: string[] }

type Block =
    | { type: 'p'; text: string }
    | { type: 'quote'; text: string }
    | { type: 'h'; level: number; text: string }
    | { type: 'ul'; start: number; items: string[] }
    | { type: 'ol'; start: number; items: string[] }
    | { type: 'code'; lang: string; text: string }
    | { type: 'table'; headers: string[]; rows: string[][] }

const FENCE = /^\s*```(.*)$/
const HEADING = /^(#{1,3})\s+(.*)$/
const QUOTE = /^>\s?(.*)$/
const BULLET = /^\s*[-*+]\s+(.*)$/
const ORDERED = /^\s*(\d+)[.)]\s+(.*)$/
const TABLE_SEP = /^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$/
const SAFE_HREF = /^(https?:|mailto:|\/|#)/i

const startsBlock = (line: string) =>
    FENCE.test(line) || HEADING.test(line) || QUOTE.test(line) || BULLET.test(line) || ORDERED.test(line)

function splitTableRow(line: string): string[] {
    const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '')
    return trimmed.split('|').map((cell) => cell.trim())
}

function parseBlocks(src: string): Block[] {
    const lines = src.split('\n')
    const blocks: Block[] = []
    let i = 0
    while (i < lines.length) {
        const line = lines[i]
        const fence = line.match(FENCE)
        if (fence) {
            const body: string[] = []
            i += 1
            while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) {
                body.push(lines[i])
                i += 1
            }
            i += 1
            blocks.push({ type: 'code', lang: fence[1].trim(), text: body.join('\n') })
            continue
        }
        if (!line.trim()) {
            i += 1
            continue
        }
        const heading = line.match(HEADING)
        if (heading) {
            blocks.push({ type: 'h', level: heading[1].length, text: heading[2] })
            i += 1
            continue
        }
        if (line.includes('|') && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1])) {
            const headers = splitTableRow(line)
            const rows: string[][] = []
            i += 2
            while (i < lines.length && lines[i].trim() && lines[i].includes('|') && !startsBlock(lines[i])) {
                rows.push(splitTableRow(lines[i]))
                i += 1
            }
            blocks.push({ type: 'table', headers, rows })
            continue
        }
        const list = BULLET.test(line) ? BULLET : ORDERED.test(line) ? ORDERED : QUOTE.test(line) ? QUOTE : null
        if (list) {
            const items: string[] = []
            const start = Number.parseInt(line.match(ORDERED)?.[1] ?? '1', 10)
            while (i < lines.length && list.test(lines[i])) {
                const match = lines[i].match(list)!
                items.push(match[match.length - 1])
                i += 1
            }
            if (list === QUOTE) {
                blocks.push({ type: 'quote', text: items.join('\n') })
            } else {
                blocks.push({ type: list === BULLET ? 'ul' : 'ol', start, items })
            }
            continue
        }
        const body = [line]
        i += 1
        while (i < lines.length && lines[i].trim() && !startsBlock(lines[i])) {
            body.push(lines[i])
            i += 1
        }
        blocks.push({ type: 'p', text: body.join('\n') })
    }
    return blocks
}

// urls like wikipedia's carry their own parentheses
function closingParen(src: string, from: number) {
    let depth = 0
    for (let i = from; i < src.length; i += 1) {
        if (src[i] === '(') {
            depth += 1
        } else if (src[i] === ')') {
            if (!depth) {
                return i
            }
            depth -= 1
        }
    }
    return -1
}

const CITATION_GROUP_AT =
    /^(?:(?:\[|【)\s*(?:(?:K\d+|M\d+|A\d+|\d+)(?:\s*[,，、;；]\s*(?:K\d+|M\d+|A\d+|\d+))*)\s*(?:\]|】)\s*)+/

const REDUNDANT_SOURCE_PAREN_OPEN =
    /^[ \t]*([（(])\s*(?:参考|引用)?(?:来源|出处|Source|Citation|Ref)\s*[:：]/i

function findMatchingSourceParen(src: string, openIdx: number, maxLen = 140): number {
    const openChar = src[openIdx]
    const closeChar = openChar === '（' ? '）' : ')'
    let depth = 0
    for (let j = openIdx; j < src.length; j += 1) {
        const ch = src[j]
        if (ch === '\n' || j - openIdx > maxLen) {
            return -1
        }
        if (ch === openChar) {
            depth += 1
        } else if (ch === closeChar) {
            depth -= 1
            if (depth === 0) {
                return j
            }
        }
    }
    return -1
}

function matchTrailingRedundantSourceParen(slice: string, final: boolean): number {
    const openMatch = slice.match(REDUNDANT_SOURCE_PAREN_OPEN)
    if (!openMatch) {
        return 0
    }
    const openIdx = openMatch[0].indexOf(openMatch[1])
    const closeIdx = findMatchingSourceParen(slice, openIdx)
    if (closeIdx >= 0) {
        const inner = slice.slice(openIdx + 1, closeIdx)
        if (inner.includes('](http')) {
            return 0
        }
        return closeIdx + 1
    }
    if (!final && !slice.includes('\n') && slice.length <= 140) {
        return slice.length
    }
    return 0
}

function extractCitationKeys(text: string, citationMap: ReadonlyMap<string, CitationRef>): string[] {
    const keys: string[] = []
    for (const match of text.matchAll(
        /(?:\[|【)\s*((?:K\d+|M\d+|A\d+|\d+)(?:\s*[,，、;；]\s*(?:K\d+|M\d+|A\d+|\d+))*)\s*(?:\]|】)(?!\()/g,
    )) {
        for (const keyMatch of match[1].matchAll(/\b(K\d+|M\d+|A\d+|\d+)\b/g)) {
            if (citationMap.has(keyMatch[1])) {
                keys.push(keyMatch[1])
            }
        }
    }
    return Array.from(new Set(keys))
}

function plainInlineText(nodes: Inline[]): string {
    return nodes
        .map((n) => {
            if (n.type === 'text' || n.type === 'code') return n.text
            if (n.type === 'citation') return ''
            return plainInlineText(n.children)
        })
        .join('')
}

// while streaming, an unclosed marker counts as closed so text never flashes raw asterisks and then reflows
function parseInline(src: string, final: boolean, citationMap?: ReadonlyMap<string, CitationRef>): Inline[] {
    const out: Inline[] = []
    let text = ''
    let i = 0
    const flush = () => {
        if (text) {
            out.push({ type: 'text', text })
            text = ''
        }
    }
    const close = (marker: string, from: number) => {
        const end = src.indexOf(marker, from)
        return end < 0 && final ? -2 : end
    }
    while (i < src.length) {
        const c = src[i]
        const next = src[i + 1] ?? ''
        if ((c === '[' || c === '【') && citationMap && citationMap.size > 0) {
            const slice = src.slice(i)
            const match = slice.match(CITATION_GROUP_AT)
            if (match && slice[match[0].length] !== '(') {
                const keys = Array.from(match[0].matchAll(/\b(K\d+|M\d+|A\d+|\d+)\b/g), (m) => m[1]).filter((k) =>
                    citationMap.has(k),
                )
                if (keys.length > 0) {
                    flush()
                    out.push({ type: 'citation', keys: Array.from(new Set(keys)) })
                    i += match[0].trimEnd().length
                    i += matchTrailingRedundantSourceParen(src.slice(i), final)
                    continue
                }
            }
        }
        if ((c === '（' || c === '(') && citationMap && citationMap.size > 0) {
            const slice = src.slice(i)
            const openMatch = slice.match(REDUNDANT_SOURCE_PAREN_OPEN)
            const closeIdx = openMatch && openMatch[0].startsWith(c) ? findMatchingSourceParen(slice, 0) : -1
            if (openMatch && closeIdx >= 0) {
                const inner = slice.slice(1, closeIdx)
                if (!inner.includes('](http')) {
                    const wrappedKeys = extractCitationKeys(inner, citationMap)
                    if (wrappedKeys.length > 0) {
                        flush()
                        out.push({ type: 'citation', keys: wrappedKeys })
                        i += closeIdx + 1
                        continue
                    }
                    const afterParen = slice.slice(closeIdx + 1)
                    const wsLen = afterParen.match(/^[ \t]*/)?.[0].length ?? 0
                    const rest = afterParen.slice(wsLen)
                    const nextCit = rest.match(CITATION_GROUP_AT)
                    if (
                        nextCit &&
                        rest[nextCit[0].length] !== '(' &&
                        Array.from(nextCit[0].matchAll(/\b(K\d+|M\d+|A\d+|\d+)\b/g), (m) => m[1]).some((k) =>
                            citationMap.has(k),
                        )
                    ) {
                        i += closeIdx + 1 + wsLen
                        continue
                    }
                }
                const afterPrefix = slice.slice(openMatch[0].length, closeIdx).trim()
                if (afterPrefix.startsWith('[')) {
                    const bracket = afterPrefix.indexOf(']', 1)
                    if (bracket > 0 && afterPrefix[bracket + 1] === '(') {
                        const paren = closingParen(afterPrefix, bracket + 2)
                        if (paren === afterPrefix.length - 1) {
                            const href = afterPrefix.slice(bracket + 2, paren)
                            if (SAFE_HREF.test(href)) {
                                flush()
                                out.push({
                                    type: 'link',
                                    href,
                                    children: parseInline(afterPrefix.slice(1, bracket), final, citationMap),
                                })
                                i += closeIdx + 1
                                continue
                            }
                        }
                    }
                }
            }
        }
        if (c === '`') {
            const end = close('`', i + 1)
            if (end !== -2) {
                flush()
                out.push({ type: 'code', text: src.slice(i + 1, end < 0 ? undefined : end) })
                i = end < 0 ? src.length : end + 1
                continue
            }
        } else if (c === '*' && next === '*' && src[i + 2] && !/\s/.test(src[i + 2])) {
            const end = close('**', i + 2)
            if (end !== -2) {
                flush()
                out.push({
                    type: 'strong',
                    children: parseInline(src.slice(i + 2, end < 0 ? undefined : end), final, citationMap),
                })
                i = end < 0 ? src.length : end + 2
                continue
            }
        } else if ((c === '*' || (c === '_' && !/\w/.test(src[i - 1] ?? ''))) && next && !/\s/.test(next)) {
            const end = close(c, i + 1)
            if (end !== -2) {
                flush()
                out.push({
                    type: 'em',
                    children: parseInline(src.slice(i + 1, end < 0 ? undefined : end), final, citationMap),
                })
                i = end < 0 ? src.length : end + 1
                continue
            }
        } else if (c === '[') {
            const bracket = src.indexOf(']', i + 1)
            const after = src[bracket + 1]
            const pending = bracket < 0 || after === undefined
            if ((pending && !final) || after === '(') {
                const paren = after === '(' ? closingParen(src, bracket + 2) : -1
                if (!(final && after === '(' && paren < 0)) {
                    const href = paren >= 0 ? src.slice(bracket + 2, paren) : undefined
                    const validHref = href && SAFE_HREF.test(href) ? href : undefined
                    flush()
                    out.push({
                        type: 'link',
                        href: validHref,
                        children: parseInline(src.slice(i + 1, bracket < 0 ? undefined : bracket), final, citationMap),
                    })
                    i = paren >= 0 ? paren + 1 : after === '(' || bracket < 0 ? src.length : bracket + 1
                    if (validHref) {
                        i += matchTrailingRedundantSourceParen(src.slice(i), final)
                    }
                    continue
                }
            }
        }
        text += c
        i += 1
    }
    flush()
    return out
}

const CJK_START = /^[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u
const STREAM_TOKEN =
    /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]{1,2}[\u3001-\u303F\uFF01-\uFF1F\uFF08-\uFF09\uFF1A-\uFF1B]?|[^\s\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]+/gu
const INLINE_SPLIT =
    /(\s+|[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]{1,2}[\u3001-\u303F\uFF01-\uFF1F\uFF08-\uFF09\uFF1A-\uFF1B]?)/u

// Reveal complete Latin words and incremental CJK phrases so neither English nor Chinese stalls while streaming.
export function wordEnds(text: string, final: boolean) {
    const ends: number[] = []
    for (const match of text.matchAll(STREAM_TOKEN)) {
        const token = match[0]
        const end = match.index + token.length
        if (end < text.length || final || CJK_START.test(token)) {
            ends.push(end)
        }
    }
    return ends
}

const fresh = { at: 0, n: 0 }

function Word({ animate, ink, children }: { animate: boolean; ink?: string; children: React.ReactNode }) {
    const ref = useRef<HTMLSpanElement>(null)

    useLayoutEffect(() => {
        const el = ref.current
        if (!el || !animate) {
            return
        }
        // words that mount in the same frame stagger in reading order
        const now = performance.now()
        if (now - fresh.at > 8) {
            fresh.at = now
            fresh.n = 0
        }
        const delay = Math.min(fresh.n * STAGGER_MS, MAX_STAGGER_MS)
        fresh.n += 1
        el.animate([{ filter: 'blur(5px)' }, { filter: 'blur(0px)' }], {
            duration: SHARPEN_MS,
            delay,
            easing: 'cubic-bezier(0.2, 0.7, 0.3, 1)',
            fill: 'backwards',
        })
        el.animate([{ opacity: 0 }, { opacity: 1 }], {
            duration: DEVELOP_MS,
            delay,
            easing: 'cubic-bezier(0.25, 0.6, 0.35, 1)',
            fill: 'backwards',
        })
        if (ink) {
            const settled = getComputedStyle(el).color
            el.animate([{ color: ink }, { color: settled }], { duration: DEVELOP_MS, delay, easing: 'ease-out', fill: 'backwards' })
        }
    }, [animate, ink])

    return <span ref={ref}>{children}</span>
}

type Ctx = {
    i: number
    from: number
    ink?: string
    caret: React.ReactNode
    citations?: ReadonlyMap<string, CitationRef>
    onSelectCitation?: (citation: CitationRef) => void
}

function renderInline(nodes: Inline[], ctx: Ctx): React.ReactNode[] {
    return nodes.flatMap((node, nodeIdx): React.ReactNode[] => {
        if (node.type === 'text') {
            // Static / settled / reduced-motion text needs zero per-word <Word> fibers or Web Animations.
            if (ctx.from === Infinity) {
                if (!node.text.includes('\n')) {
                    return [node.text]
                }
                return node.text.split('\n').flatMap((part, idx) =>
                    idx === 0 ? [part] : [<br key={`b${nodeIdx}-${idx}`} />, part],
                )
            }
            return node.text.split(INLINE_SPLIT).map((token, t) => {
                if (!token) {
                    return null
                }
                if (/^\s+$/.test(token)) {
                    return token.includes('\n') ? <br key={`b${nodeIdx}-${t}`} /> : token
                }
                ctx.i += 1
                return (
                    <Word key={`w${ctx.i}`} animate={ctx.i > ctx.from} ink={ctx.ink}>
                        {token}
                    </Word>
                )
            })
        }
        if (node.type === 'citation') {
            const resolved = node.keys
                .map((k) => ctx.citations?.get(k))
                .filter((item): item is CitationRef => Boolean(item))
            if (resolved.length === 0) return []
            ctx.i += 1
            return [
                <InlineCitationPill
                    key={`cit${nodeIdx}-${ctx.i}`}
                    citations={resolved}
                    onSelect={ctx.onSelectCitation}
                />,
            ]
        }
        if (node.type === 'code') {
            ctx.i += 1
            return [
                <Word key={`w${ctx.i}`} animate={ctx.i > ctx.from} ink={ctx.ink}>
                    <code className="rounded-md bg-black/[0.05] px-1.5 py-0.5 font-mono text-[0.85em] dark:bg-white/[0.08]">
                        {node.text}
                    </code>
                </Word>,
            ]
        }
        const children = renderInline(node.children, ctx)
        if (node.type === 'strong') {
            return [
                <strong key={`s${nodeIdx}`} className="font-semibold">
                    {children}
                </strong>,
            ]
        }
        if (node.type === 'em') {
            return [<em key={`e${nodeIdx}`}>{children}</em>]
        }
        if (node.type === 'link' && node.href && /^https?:\/\//i.test(node.href) && ctx.onSelectCitation) {
            ctx.i += 1
            const linkLabel = plainInlineText(node.children).trim()
            const matched = ctx.citations?.get(node.href) ?? webLinkToCitationRef(node.href, linkLabel)
            return [
                <InlineCitationPill
                    key={`wcit${nodeIdx}-${ctx.i}`}
                    citations={[matched]}
                    onSelect={ctx.onSelectCitation}
                />,
            ]
        }
        return [
            node.href ? (
                <a
                    key={`a${nodeIdx}`}
                    href={node.href}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="underline decoration-[1.5px] underline-offset-4"
                    style={{ textDecorationColor: `color-mix(in srgb, ${ctx.ink ?? 'currentColor'} 40%, transparent)` }}
                >
                    {children}
                </a>
            ) : (
                <span key={`a${nodeIdx}`} className="underline decoration-[1.5px] underline-offset-4 opacity-80">
                    {children}
                </span>
            ),
        ]
    })
}

type CaretTrack = { x: number; y: number; glide?: Animation } | null

function Caret({ ink, reduced, trackRef }: { ink?: string; reduced: boolean; trackRef: React.RefObject<CaretTrack> }) {
    const ref = useRef<HTMLSpanElement>(null)

    // the dot slides to each new word, starting from wherever it visibly is so a slide cut short never snaps back
    useLayoutEffect(() => {
        const el = ref.current
        if (!el) {
            return
        }
        const last = trackRef.current
        const offset = (last?.glide?.effect as KeyframeEffect | null | undefined)?.target === el ? Number.parseFloat(getComputedStyle(el).translate) || 0 : 0
        const rect = el.getBoundingClientRect()
        const x = rect.left - offset
        if (last && last.x === x && last.y === rect.top) {
            return
        }
        last?.glide?.cancel()
        const from = last ? last.x + offset - x : 0
        const sameLine = last && Math.abs(last.y - rect.top) <= 2
        trackRef.current = {
            x,
            y: rect.top,
            glide:
                sameLine && from < 0 && !reduced
                    ? el.animate([{ translate: `${from}px 0` }, { translate: '0 0' }], {
                          duration: GLIDE_MS,
                          easing: 'cubic-bezier(0.25, 0.8, 0.3, 1)',
                      })
                    : undefined,
        }
    })

    return (
        <span
            ref={ref}
            aria-hidden
            data-slot="streaming-response-caret"
            className="ml-1.5 inline-block size-[0.4em] rounded-full bg-current align-[0.05em] opacity-60 motion-safe:animate-pulse"
            style={ink ? { backgroundColor: ink } : undefined}
        />
    )
}

function CodeBlock({ lang, text, children }: { lang: string; text: string; children: React.ReactNode }) {
    const [copied, setCopied] = useState(false)
    const timer = useRef<number | undefined>(undefined)
    useEffect(() => () => window.clearTimeout(timer.current), [])

    const copy = () => {
        navigator.clipboard?.writeText(text).catch(() => {})
        setCopied(true)
        window.clearTimeout(timer.current)
        timer.current = window.setTimeout(() => setCopied(false), COPIED_MS)
    }

    return (
        <div className="overflow-hidden rounded-2xl border border-black/[0.06] bg-black/[0.03] dark:border-white/[0.08] dark:bg-white/[0.04]">
            <div className="flex h-9 items-center justify-between pr-1.5 pl-4 text-[12px] text-black/45 dark:text-white/45">
                <span className="font-mono">{lang || 'code'}</span>
                <IconButton label={copied ? 'Copied' : 'Copy code'} onClick={copy} className="size-7">
                    <SwapIcon on={copied} off={<Copy className="size-3.5" />} onIcon={<Check className="size-3.5" />} />
                </IconButton>
            </div>
            <pre className="overflow-x-auto px-4 pb-4 font-mono text-[13px] leading-6">
                <code>{children}</code>
            </pre>
        </div>
    )
}

function IconButton({
    label,
    pressed,
    className,
    ...props
}: React.ComponentProps<'button'> & { label: string; pressed?: boolean }) {
    return (
        <button
            type="button"
            aria-label={label}
            title={label}
            aria-pressed={pressed}
            className={cn(
                'relative flex size-8 cursor-pointer items-center justify-center rounded-full outline-none transition-colors hover:bg-black/[0.05] hover:text-black focus-visible:ring-2 focus-visible:ring-black/20 dark:hover:bg-white/[0.08] dark:hover:text-white dark:focus-visible:ring-white/30',
                className,
            )}
            {...props}
        />
    )
}

function SwapIcon({ on, off, onIcon }: { on: boolean; off: React.ReactNode; onIcon: React.ReactNode }) {
    const reduced = useReducedMotion()
    return (
        <span className="grid">
            <AnimatePresence initial={false}>
                <motion.span
                    key={on ? 'on' : 'off'}
                    className="col-start-1 row-start-1 grid place-items-center"
                    initial={{ scale: 0.5, opacity: 0, filter: 'blur(3px)' }}
                    animate={{ scale: 1, opacity: 1, filter: 'blur(0px)' }}
                    exit={{ scale: 0.5, opacity: 0, filter: 'blur(3px)' }}
                    transition={reduced ? INSTANT : SWAP}
                >
                    {on ? onIcon : off}
                </motion.span>
            </AnimatePresence>
        </span>
    )
}

export type StreamingResponseProps = Omit<React.ComponentProps<'div'>, 'children'> & {
    text: string
    status?: StreamingResponseStatus
    speed?: number
    ink?: string
    actions?: boolean
    citations?: ReadonlyMap<string, CitationRef>
    onSelectCitation?: (citation: CitationRef) => void
    defaultFeedback?: StreamingResponseFeedback
    onFeedback?: (feedback: StreamingResponseFeedback) => void
    onRetry?: () => void
    onCopy?: (text: string) => void
}

function StreamingResponse({
    text,
    status = 'done',
    speed = SPEED,
    ink,
    actions = true,
    citations,
    onSelectCitation,
    defaultFeedback = null,
    onFeedback,
    onRetry,
    onCopy,
    className,
    ...props
}: StreamingResponseProps) {
    const reduced = !!useReducedMotion()
    const streaming = status === 'streaming'

    // text that is already there on mount, like history, shows at once without animating
    const [initial] = useState(() => (status === 'streaming' ? 0 : text.length))
    const [shown, setShown] = useState(initial)
    const [initialWords] = useState(() => {
        if (status !== 'streaming' || initial === 0) return Infinity
        const ctx: Ctx = { i: 0, from: Infinity, ink, caret: null }
        parseBlocks(text.slice(0, initial)).forEach((block) => renderBlock(block, ctx, false))
        return ctx.i
    })
    const count = useRef(status === 'streaming' ? wordEnds(text.slice(0, initial), true).length : 0)
    const wait = useRef(0)
    const [run, setRun] = useState(0)
    const seen = useRef(text.slice(0, initial))

    useEffect(() => {
        if (status === 'stopped') {
            return
        }
        // Historical / completed static text never needs wordEnds() or requestAnimationFrame ticks.
        if (!streaming && (shown >= text.length || reduced)) {
            if (shown !== text.length) setShown(text.length)
            seen.current = text
            return
        }
        const ends = wordEnds(text, !streaming)
        let frame = 0
        let last = performance.now()
        const tick = (now: number) => {
            wait.current -= Math.min(now - last, 100)
            last = now
            // anything but an append, like a regenerated answer, starts over
            if (!text.startsWith(seen.current)) {
                count.current = 0
                wait.current = 0
                seen.current = ''
                setRun((n) => n + 1)
            }
            if (reduced) {
                count.current = ends.length
            }
            // tokens land smoothly and catch up quickly on bursts
            while (wait.current <= 0 && count.current < ends.length) {
                const backlog = ends.length - count.current
                const chunk = 1 + Math.floor(Math.random() * MAX_CHUNK) + Math.floor(backlog / CATCH_UP)
                count.current = Math.min(ends.length, count.current + chunk)
                const tail = text[ends[count.current - 1] - 1]
                const pause = /[.!?。！？]/.test(tail) ? SENTENCE_PAUSE_MS : /[,;:，；：]/.test(tail) ? CLAUSE_PAUSE_MS : 0
                const gap = ((chunk * 1000) / Math.max(speed, 1)) * (0.5 + Math.random())
                wait.current += (gap + pause) / (1 + backlog / CATCH_UP)
            }
            // a finished answer ending in whitespace still counts as fully shown
            const end = !streaming && count.current >= ends.length ? text.length : (ends[count.current - 1] ?? 0)
            seen.current = text.slice(0, end)
            setShown(end)
            if (count.current < ends.length) {
                frame = requestAnimationFrame(tick)
            }
        }
        frame = requestAnimationFrame(tick)
        return () => cancelAnimationFrame(frame)
    }, [text, status, streaming, speed, reduced, shown])

    const visible = streaming || status === 'stopped' ? text.slice(0, shown) : text
    const settled = status === 'stopped' || (!streaming && shown >= text.length)
    const caretTrack = useRef<CaretTrack>(null)
    const staticRender = reduced || !streaming
    const content = React.useMemo(() => {
        const caret = !settled ? <Caret key="caret" ink={ink} reduced={reduced} trackRef={caretTrack} /> : null
        const ctx: Ctx = {
            i: 0,
            from: staticRender ? Infinity : run ? 0 : initialWords,
            ink,
            caret,
            citations,
            onSelectCitation,
        }
        const blocks = parseBlocks(visible)
        return blocks.map((block, n) => (
            <React.Fragment key={`b${run}-${n}`}>{renderBlock(block, ctx, n === blocks.length - 1 && !!caret, !streaming)}</React.Fragment>
        ))
    }, [visible, settled, staticRender, run, initialWords, ink, reduced, citations, onSelectCitation, streaming])
    const caret = !settled ? <Caret key="caret" ink={ink} reduced={reduced} trackRef={caretTrack} /> : null

    const [feedback, setFeedback] = useState<StreamingResponseFeedback>(defaultFeedback)
    const [copied, setCopied] = useState(false)
    const [spins, setSpins] = useState(0)
    const copyTimer = useRef<number | undefined>(undefined)
    useEffect(() => () => window.clearTimeout(copyTimer.current), [])

    const copy = () => {
        // after a stop, copy what the reader actually saw
        const value = status === 'stopped' ? visible : text
        navigator.clipboard?.writeText(value).catch(() => {})
        onCopy?.(value)
        setCopied(true)
        window.clearTimeout(copyTimer.current)
        copyTimer.current = window.setTimeout(() => setCopied(false), COPIED_MS)
    }

    const vote = (value: 'up' | 'down') => {
        const next = feedback === value ? null : value
        setFeedback(next)
        onFeedback?.(next)
    }

    return (
        <div
            data-slot="streaming-response"
            data-status={status}
            aria-busy={!settled}
            className={cn('flex flex-col text-[0.9375rem] leading-7', className)}
            {...props}
        >
            <div className="flex flex-col gap-4 break-words">{content.length ? content : caret && <p>{caret}</p>}</div>

            <AnimatePresence>
                {actions && settled && (
                    <motion.div
                        key="actions"
                        data-slot="streaming-response-actions"
                        variants={rowVariants}
                        initial={reduced ? false : 'hidden'}
                        animate="show"
                        exit="hidden"
                        className="-ml-2 mt-2 flex items-center text-black/45 dark:text-white/45"
                    >
                        <motion.span variants={itemVariants}>
                            <IconButton label={copied ? '已复制' : '复制'} onClick={copy}>
                                <SwapIcon on={copied} off={<Copy className="size-4" />} onIcon={<Check className="size-4" />} />
                            </IconButton>
                        </motion.span>
                        {onRetry && (
                            <motion.span variants={itemVariants}>
                                <IconButton
                                    label="重试"
                                    onClick={() => {
                                        setSpins((n) => n + 1)
                                        onRetry()
                                    }}
                                >
                                    <motion.span
                                        key={spins}
                                        className="grid place-items-center"
                                        initial={spins && !reduced ? { rotate: 0 } : false}
                                        animate={{ rotate: -360 }}
                                        transition={{ type: 'spring', duration: 0.7, bounce: 0.2 }}
                                    >
                                        <RotateCcw className="size-4" />
                                    </motion.span>
                                </IconButton>
                            </motion.span>
                        )}
                        {(['up', 'down'] as const).map((value) => {
                            const active = feedback === value
                            const Icon = value === 'up' ? ThumbsUp : ThumbsDown
                            return (
                                <motion.span key={value} variants={itemVariants}>
                                    <IconButton
                                        label={value === 'up' ? '有帮助' : '需改进'}
                                        pressed={active}
                                        onClick={() => vote(value)}
                                        className={active ? 'text-black dark:text-white' : undefined}
                                        style={active && ink ? { color: ink } : undefined}
                                    >
                                        <motion.span
                                            key={String(active)}
                                            className="grid place-items-center"
                                            initial={active && !reduced ? { scale: 0.6, rotate: value === 'up' ? -14 : 14 } : false}
                                            animate={{ scale: 1, rotate: 0 }}
                                            transition={POP}
                                        >
                                            <Icon className="size-4" fill={active ? 'currentColor' : 'none'} fillOpacity={0.2} />
                                        </motion.span>
                                    </IconButton>
                                </motion.span>
                            )
                        })}
                    </motion.div>
                )}
            </AnimatePresence>
        </div>
    )
}

function renderBlock(block: Block, ctx: Ctx, caret: boolean, final = true): React.ReactNode {
    const inline = (src: string, withCaret: boolean) => {
        const nodes = renderInline(parseInline(src, final, ctx.citations), ctx)
        return withCaret ? [...nodes, ctx.caret] : nodes
    }
    if (block.type === 'code') {
        // each line fades in as a unit, since code reads by line rather than by word
        const lines = block.text.split('\n').map((line, n) => {
            ctx.i += 1
            return (
                <React.Fragment key={`l${ctx.i}`}>
                    {n > 0 && '\n'}
                    <Word animate={ctx.i > ctx.from} ink={ctx.ink}>
                        {line}
                    </Word>
                </React.Fragment>
            )
        })
        return (
            <CodeBlock lang={block.lang} text={block.text}>
                {lines}
                {caret && ctx.caret}
            </CodeBlock>
        )
    }
    if (block.type === 'h') {
        const Tag = (['h3', 'h4', 'h5'] as const)[block.level - 1]
        return (
            <Tag className={cn('font-semibold tracking-tight', block.level === 1 ? 'text-xl' : block.level === 2 ? 'text-lg' : 'text-base')}>
                {inline(block.text, caret)}
            </Tag>
        )
    }
    if (block.type === 'quote') {
        return (
            <blockquote className="border-l-2 border-black/15 pl-4 text-black/70 dark:border-white/20 dark:text-white/70">
                {inline(block.text, caret)}
            </blockquote>
        )
    }
    if (block.type === 'ul' || block.type === 'ol') {
        const List = block.type
        return (
            <List
                start={block.type === 'ol' && block.start !== 1 ? block.start : undefined}
                className={cn(
                    'flex flex-col gap-1.5 pl-5 marker:text-black/35 dark:marker:text-white/35',
                    block.type === 'ul' ? 'list-disc' : 'list-decimal marker:tabular-nums',
                )}
            >
                {block.items.map((item, n) => (
                    <li key={n} className="pl-1">
                        {inline(item, caret && n === block.items.length - 1)}
                    </li>
                ))}
            </List>
        )
    }
    if (block.type === 'table') {
        return (
            <div className="overflow-x-auto rounded-xl border border-black/[0.08] dark:border-white/[0.1]">
                <table className="w-full border-collapse text-left text-sm">
                    <thead className="bg-black/[0.03] dark:bg-white/[0.04]">
                        <tr>
                            {block.headers.map((header, hIdx) => (
                                <th key={hIdx} className="border-b border-black/[0.08] px-3 py-2 font-semibold dark:border-white/[0.1]">
                                    {inline(header, false)}
                                </th>
                            ))}
                        </tr>
                    </thead>
                    <tbody>
                        {block.rows.map((row, rIdx) => (
                            <tr key={rIdx} className="border-b border-black/[0.06] last:border-b-0 dark:border-white/[0.06]">
                                {block.headers.map((_, cIdx) => (
                                    <td key={cIdx} className="px-3 py-2 align-top">
                                        {inline(row[cIdx] ?? '', caret && rIdx === block.rows.length - 1 && cIdx === block.headers.length - 1)}
                                    </td>
                                ))}
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
        )
    }
    return <p>{inline(block.text, caret)}</p>
}

const MemoStreamingResponse = React.memo(StreamingResponse)

export { MemoStreamingResponse as StreamingResponse }
export default MemoStreamingResponse
