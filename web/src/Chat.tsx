// The Chat page: conversations, messages, message box and settings over the local chat model.
// Before it can answer, ChatSetup walks through: install the engine, download a model, load it.
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useChat, splitThinking, type Chat as ChatState, type Msg } from './useChat'
import { Markdown } from './markdown'
import { Icon } from './icons'
import { Button, IconButton, SliderRow, copyText } from './ui'
import type { LlmModel, LlmProgress } from './api'

const ASK = [
  'Which router bits do I need for a 3D relief in oak?',
  'Write a short product text for a carved wooden wall panel.',
  'What does the G-code command F do, and in which unit?',
  'Write a Python function that reads an STL and gives its size.',
]

const ABOUT: Record<string, string> = {          // plainer than the catalogue text
  'ternary-q2': 'Gives the best answers. Needs more graphics memory.',
  'binary-q1': 'Half the size and faster to start, but makes more mistakes.',
}

function Log({ lines }: { lines: string[] }) {
  const ref = useRef<HTMLPreElement>(null)
  useLayoutEffect(() => { if (ref.current) ref.current.scrollTop = ref.current.scrollHeight }, [lines])
  return lines.length ? <pre ref={ref} className="log">{lines.join('\n')}</pre> : null
}

function Loading({ p }: { p: LlmProgress }) {
  const gb = (n: number) => (n / 1e9).toFixed(1)
  return <div className="stack"><span className="hint num">Downloading, {gb(p.done)} of {gb(p.total)} GB</span><div className="bar"><i style={{ width: `${p.percent}%` }} /></div></div>
}

function ModelCard({ m, c, about }: { m: LlmModel; c: ChatState; about?: boolean }) {
  const llm = c.llm!, here = !!llm.models[m.key], on = llm.loaded === m.key, blocked = llm.busy || c.streaming
  const starting = llm.busy && llm.action === 'start'
  return (
    <div className={`card stack ${on ? 'on' : ''}`}>
      <div className="hflex"><b className="grow">{m.label}</b><span className="mut num">{m.size_gb.toFixed(1)} GB</span></div>
      {about && <span className="hint">{ABOUT[m.key] || m.blurb}</span>}
      {llm.progress?.key === m.key ? <Loading p={llm.progress} />
        : on ? <span className="hflex" style={{ color: 'var(--green)', fontWeight: 600 }}><Icon name="check" size={14} sw={2.4} />In use</span>
        : here ? <div className="hflex"><Button size="sm" kind={about && llm.built ? 'copper' : 'plain'} busy={starting} disabled={blocked || !llm.built} onClick={() => c.loadModel(m.key)}>{starting ? 'Starting…' : 'Use this model'}</Button>{!llm.built && <span className="hint">Install the engine first.</span>}</div>
        : <div><Button size="sm" disabled={blocked} onClick={() => c.download([m.key])}>Download</Button></div>}
    </div>
  )
}

function ChatSetup({ c }: { c: ChatState }) {
  const llm = c.llm
  if (!llm) return <div className="chat-scroll"><p className="mut">Checking the chat engine…</p></div>
  const tc = llm.toolchain, missing = (['git', 'cmake'] as const).filter((k) => !tc[k])
  const installing = llm.busy && llm.action === 'install'
  return (
    <div className="chat-scroll"><div className="chat-col vflex" style={{ gap: 16 }}>
      <div><h2 style={{ fontSize: 20, fontWeight: 660 }}>{llm.built ? 'Choose a chat model' : 'Set up the chat once'}</h2><p className="mut" style={{ marginTop: 4 }}>It runs on your own PC. Nothing is sent to the internet.</p></div>
      {!llm.built && (
        <section className="card stack">
          <div className="hflex"><b className="grow">1. Install the chat engine</b><Button size="sm" kind="copper" busy={installing} disabled={llm.busy} onClick={c.install}>{installing ? 'Installing…' : 'Install'}</Button></div>
          <span className="hint">{tc.prebuilt_gpu === 'cuda' ? 'Uses your NVIDIA card. About 650 MB.' : tc.prebuilt_gpu === 'metal' ? 'Uses the Apple graphics chip. About 11 MB.' : 'No NVIDIA card found, so answers will be slow.'}</span>
          {!installing && <span className="hint">Does the install not work? <button type="button" className="link" disabled={llm.busy || missing.length > 0} onClick={c.installFromSource}>Build it from source</button>{missing.length > 0 && ` (needs ${missing.join(' and ')})`}</span>}
          {llm.progress.key === 'engine' && llm.progress.total > 0 && <Loading p={llm.progress} />}
          {(installing || llm.error) && <Log lines={llm.log} />}
        </section>
      )}
      <section className="stack" style={{ gap: 8 }}>
        {!llm.built && <b>2. Choose a model</b>}
        {llm.catalog.map((m) => <ModelCard key={m.key} m={m} c={c} about />)}
        {(llm.action === 'download' || llm.action === 'start') && (llm.busy || llm.error) && <Log lines={llm.log} />}
        {Object.values(llm.models).some(Boolean) && <span className="hint" style={{ overflowWrap: 'anywhere' }}>Models are stored in {llm.models_dir}</span>}
      </section>
      {llm.error && <div className="note bad" role="alert"><Icon name="warning" size={16} /><span>{llm.error}</span></div>}
    </div></div>
  )
}

function Thinking({ text, live }: { text: string; live: boolean }) {
  const [open, setOpen] = useState(false)
  if (!text) return null
  return <div className="think"><button type="button" className="link" aria-expanded={open} onClick={() => setOpen(!open)}>{live ? 'Thinking…' : open ? 'Hide its thoughts' : 'Show its thoughts'}</button>{open && <p>{text}</p>}</div>
}

function Message({ m, live, last, onAgain }: { m: Msg; live: boolean; last: boolean; onAgain: () => void }) {
  const [copied, setCopied] = useState(false)
  if (m.role === 'user') return <div className="me"><div>{m.content}</div></div>
  const { thinking, answer } = splitThinking(m.content), thoughts = m.reasoning || thinking
  const copy = () => copyText(answer).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1600) }).catch(() => {})
  return (
    <div className="bot">
      <Thinking text={thoughts} live={live && !answer} />
      {answer && <Markdown text={answer} />}
      {live && (answer || !thoughts) && <span className="caret" />}
      {m.error && <div className="note bad" role="alert"><Icon name="warning" size={16} /><span>{m.error}</span></div>}
      {!live && (answer || m.error) && (
        <div className="hflex" style={{ gap: 2, marginLeft: -6 }}><IconButton icon={copied ? 'check' : 'copy'} label={copied ? 'Copied' : 'Copy the answer'} size={14} onClick={copy} />
          {last && <IconButton icon="rerun" label="Answer again" size={14} onClick={onAgain} />}
          {m.timings && <span className="hint num" style={{ marginLeft: 4 }}>{m.timings.predicted_per_second.toFixed(0)} tokens per second</span>}</div>
      )}
    </div>
  )
}

function Composer({ c }: { c: ChatState }) {
  const [text, setText] = useState('')
  const ref = useRef<HTMLTextAreaElement>(null)
  useLayoutEffect(() => { const el = ref.current; if (el) { el.style.height = 'auto'; el.style.height = `${Math.min(el.scrollHeight, 200)}px` } }, [text])
  const submit = () => { const body = text.trim(); if (!body || c.streaming) return; setText(''); c.send(body) }
  return (
    <div className="composer"><div className="chat-col">
      <div className="box">
        <textarea ref={ref} rows={1} value={text} aria-label="Your message" placeholder="Write a message" autoFocus onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit() } }} />
        {c.streaming ? <Button onClick={c.stop}><Icon name="stop" size={14} />Stop</Button> : <Button kind="copper" disabled={!text.trim()} onClick={submit}>Send</Button>}
      </div>
      <p>Runs on your own PC. It can be wrong, so check important answers.</p>
    </div></div>
  )
}

function Settings({ c }: { c: ChatState }) {
  const v = c.sampling, set = (k: keyof typeof v) => (x: number) => c.setSampling({ ...v, [k]: x })
  return (
    <aside className="chat-set" aria-label="Chat settings">
      <div className="hflex"><b className="grow">Chat settings</b><IconButton icon="x" label="Close" size={15} onClick={() => c.setSettingsOpen(false)} /></div>
      <label className="stack"><span className="lab">How it should behave</span><textarea className="field" rows={3} value={c.systemPrompt} placeholder="You are a helpful assistant" onChange={(e) => c.setSystemPrompt(e.target.value)} /></label>
      <div className="rows">
        <SliderRow label="Creativity" help="Temperature. Higher gives more varied answers. Normal is 0.7." value={v.temperature} min={0} max={2} step={0.05} base={0.7} onChange={set('temperature')} />
        <SliderRow label="Word range" help="Top-p. Lower keeps to the most likely words. Normal is 0.95." value={v.top_p} min={0.05} max={1} step={0.05} base={0.95} onChange={set('top_p')} />
        <SliderRow label="Word choices" help="Top-k. From how many words it picks the next one. Normal is 20." value={v.top_k} min={1} max={100} step={1} base={20} onChange={set('top_k')} />
        <SliderRow label="Longest answer" help="Max tokens. One token is a bit less than a word." value={v.max_tokens} min={256} max={8192} step={256} base={2048} onChange={set('max_tokens')} />
      </div>
      <Button size="sm" onClick={c.resetSampling}>Back to normal settings</Button>
      <div className="stack sec" style={{ gap: 8 }}><b>Model</b>{c.llm?.catalog.map((m) => <ModelCard key={m.key} m={m} c={c} />)}
        {c.llm?.running && <Button size="sm" disabled={c.streaming} onClick={c.unload}>Free the graphics memory</Button>}
        <span className="hint">Making a relief or a picture also frees it. The chat then has to be started again.</span></div>
    </aside>
  )
}

export default function Chat({ onMenu }: { onMenu: () => void }) {
  const c = useChat(), { messages, streaming } = c
  const scroller = useRef<HTMLDivElement>(null), pinned = useRef(true)        // follow the answer unless the user scrolls up
  const last = messages[messages.length - 1]
  useEffect(() => { const el = scroller.current; if (el && pinned.current) el.scrollTop = el.scrollHeight }, [messages, last?.content, last?.reasoning])
  const ready = !!c.llm?.built && !!c.llm?.running, model = c.llm?.catalog.find((m) => m.key === c.llm?.loaded)
  return (
    <div className="chat">
      {c.sidebarOpen && (
        <aside className="threads" aria-label="Conversations"><Button size="sm" onClick={c.newThread}><Icon name="plus" size={14} sw={2.2} />New chat</Button>
          <div>{!c.threads.length && <p className="hint" style={{ padding: '4px 8px' }}>Your chats are listed here.</p>}
            {c.threads.map((t) => <div key={t.id} className={`thread ${t.id === c.threadId ? 'on' : ''}`}><button type="button" className="cut" title={t.title} onClick={() => c.setThreadId(t.id)}>{t.title}</button><IconButton icon="trash" size={13} label={`Delete “${t.title}”`} onClick={() => c.deleteThread(t.id)} /></div>)}</div></aside>
      )}
      <div className="chat-main">
        <div className="chat-bar"><span className="menu-btn"><IconButton icon="menu" label="Open the menu" onClick={onMenu} /></span>
          <IconButton icon="panel" size={16} label={c.sidebarOpen ? 'Hide the chat list' : 'Show the chat list'} onClick={() => c.setSidebarOpen(!c.sidebarOpen)} />
          <b>Chat</b><span className="mut grow cut">{ready ? model?.label : 'No model in use'}</span>
          <IconButton icon="sliders" size={16} label="Chat settings" aria-expanded={c.settingsOpen} onClick={() => c.setSettingsOpen(!c.settingsOpen)} /></div>
        {!ready ? <ChatSetup c={c} /> : <>
          <div className="chat-scroll" ref={scroller} onScroll={() => { const el = scroller.current; if (el) pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 90 }}>
            <div className="chat-col">
              {!messages.length ? <div style={{ paddingTop: '9vh' }}><h2 style={{ fontSize: 22, fontWeight: 660 }}>What do you want to know?</h2><div className="ask">{ASK.map((q) => <button key={q} type="button" onClick={() => c.send(q)}>{q}</button>)}</div></div>
                : messages.map((m, i) => <Message key={m.id} m={m} live={streaming && i === messages.length - 1} last={i === messages.length - 1} onAgain={c.regenerate} />)}
              {c.err && !last?.error && <div className="note bad" role="alert"><Icon name="warning" size={16} /><span>{c.err}</span></div>}
            </div>
          </div><Composer c={c} /></>}
      </div>
      {c.settingsOpen && <Settings c={c} />}
    </div>
  )
}
