import React, { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Braces, Plus, FileJson, LogOut, Sparkles, ArrowUpRight, ArrowUp, CheckCircle2,
  History, Code2, RotateCcw, PanelRight, LoaderCircle, AlertCircle, Save,
} from 'lucide-react'
import Editor from './Editor'
import { api } from './api'
import './styles.css'

const EXAMPLE = 'Создай JSON-схему объекта заказа. Поля orderId (строка) и total (число не меньше нуля) обязательны'
const EDIT_EXAMPLE = 'Добавь необязательное поле currency типа string'
const LABELS = { generate: 'Генерация', chat: 'Правка в чате', manual: 'Ручная правка', restore: 'Восстановление' }
const pretty = value => JSON.stringify(value, null, 2)
const date = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium', timeStyle: 'short' })

function Brand() {
  return <div className="brand"><div className="brand-mark"><Braces size={21} /></div><div>Schema Studio</div></div>
}

function Mode({ mode }) {
  return <span className="mode"><span />{mode === 'openai' ? 'OpenAI' : 'Локальная демонстрация'}</span>
}

function Feedback({ error, info }) {
  if (!error && !info) return null
  return <div className={'feedback ' + (error ? 'error' : 'success')} role={error ? 'alert' : 'status'}>
    {error ? <AlertCircle size={17} /> : <CheckCircle2 size={17} />}
    <span>{error || info}</span>
  </div>
}

function Auth({ mode, onLogin }) {
  const [register, setRegister] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(event) {
    event.preventDefault()
    const values = Object.fromEntries(new FormData(event.currentTarget))
    setBusy(true)
    setError('')
    try {
      onLogin(await api(register ? '/register' : '/login', 'POST', values))
    } catch (problem) {
      setError(problem.message)
    } finally {
      setBusy(false)
    }
  }
  return <div className="auth-page">
    <header className="auth-header"><Brand /><Mode mode={mode} /></header>
    <main className="auth-layout">
      <section className="auth-intro">
        <div className="intro-icon"><Braces size={36} /></div>
        <h1>AI JSON Schema<br />Generator</h1>
        <p>Создавайте схемы по описанию, редактируйте их в чате и возвращайтесь к сохранённым версиям.</p>
        <div className="spec"><span /> JSON Schema Draft 2020-12</div>
      </section>
      <section className="auth-card">
        <h2>{register ? 'Создать аккаунт' : 'Вход в рабочую область'}</h2>
        <form onSubmit={submit}>
          <label>Логин<input name="login" autoComplete="username" required minLength={3} maxLength={32}
            placeholder="Латиница и цифры" /></label>
          <label>Пароль<input name="password" type="password" required minLength={8} maxLength={128}
            autoComplete={register ? 'new-password' : 'current-password'} placeholder="От 8 символов" /></label>
          <Feedback error={error} />
          <button type="submit" className="primary full" disabled={busy}>
            {register ? 'Зарегистрироваться' : 'Войти'} <ArrowUpRight size={17} />
          </button>
        </form>
        <button className="text-button" disabled={busy} onClick={() => { setRegister(!register); setError('') }}>
          {register ? 'Уже есть аккаунт? Войти' : 'Первый раз здесь? Зарегистрироваться'}
        </button>
      </section>
    </main>
  </div>
}

function Questions({ questions }) {
  return questions.length ? <div className="message assistant-message" aria-live="polite">
    <Sparkles size={16} /><div>{questions.map((question, index) => <p key={index}>{question}</p>)}</div>
  </div> : null
}

function HistoryList({ history, active, onView, busy }) {
  return <div className="history-list">
    <p className="muted">Последние 10 версий. Восстановление создаёт новую версию.</p>
    {history.map((item, index) => <article className={'version-item ' + (active === item.number ? 'selected-version' : '')} key={item.number}>
      <div className="version-head">
        <div className="version-icon"><History size={17} /></div>
        <div className="version-title"><strong>Версия {item.number} · {LABELS[item.kind]}</strong>
          <small>{item.author} · {date.format(new Date(item.created))}{index === 0 ? ' · текущая' : ''}</small>
        </div>
        <button disabled={busy} onClick={() => onView(item.number)}>Открыть <ArrowUpRight size={14} /></button>
      </div>
      <p className="version-note">{item.note}</p>
      {item.patch && <details><summary>JSON Patch</summary><pre>{pretty(item.patch)}</pre></details>}
    </article>)}
  </div>
}

function Workspace({ user, onExit }) {
  const [items, setItems] = useState([])
  const [active, setActive] = useState(null)
  const [history, setHistory] = useState([])
  const [tab, setTab] = useState('editor')
  const [text, setText] = useState('')
  const [savedText, setSavedText] = useState('')
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [chatText, setChatText] = useState('')
  const [genTurns, setGenTurns] = useState([])
  const [editTurns, setEditTurns] = useState([])
  const [genQuestions, setGenQuestions] = useState([])
  const [editQuestions, setEditQuestions] = useState([])
  const [conversation, setConversation] = useState([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [info, setInfo] = useState('')

  const dirty = Boolean(active && text !== savedText)
  const historical = Boolean(active && active.number !== active.revision)
  const canLeave = () => !dirty || window.confirm('Открыть другой экран и сбросить несохранённые изменения?')

  function accept(snapshot) {
    const formatted = pretty(snapshot.content)
    setActive(snapshot)
    setSavedText(formatted)
    setText(formatted)
    setTab('editor')
  }

  function clearChat() {
    setEditTurns([])
    setEditQuestions([])
    setChatText('')
    setConversation([])
  }

  useEffect(() => {
    api('/schemas').then(setItems).catch(problem => {
      if (problem.status === 401) onExit()
      else setError(problem.message)
    })
  }, [])

  useEffect(() => {
    if (!dirty) return
    const warn = event => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  async function task(action) {
    setBusy(true)
    setError('')
    setInfo('')
    try {
      await action()
    } catch (problem) {
      if (problem.status === 401) onExit()
      else setError(problem.message)
    } finally {
      setBusy(false)
    }
  }

  async function refresh(id) {
    const [schemas, versions] = await Promise.all([api('/schemas'), api('/schemas/' + id + '/history')])
    setItems(schemas)
    setHistory(versions)
  }

  function open(id, version) {
    if (!canLeave()) return
    task(async () => {
      const suffix = version === undefined ? '' : '/versions/' + version
      accept(await api('/schemas/' + id + suffix))
      await refresh(id)
      clearChat()
    })
  }

  function newSchema() {
    if (!canLeave()) return
    setActive(null)
    setTitle('')
    setDescription('')
    setGenTurns([])
    setGenQuestions([])
    setError('')
    setInfo('')
    clearChat()
  }

  function generate(event) {
    event.preventDefault()
    task(async () => {
      const messages = [...genTurns, description.trim()]
      const result = await api('/schemas/generate', 'POST', { title, messages })
      if (result.questions) {
        setGenTurns(messages)
        setGenQuestions(result.questions)
        setDescription('')
        return
      }
      accept(result)
      setGenTurns([])
      setGenQuestions([])
      setDescription('')
      setInfo('Схема создана и сохранена.')
      await refresh(result.id)
    })
  }

  function edit(event) {
    event.preventDefault()
    if (dirty || historical || !chatText.trim()) return
    task(async () => {
      const prompt = chatText.trim()
      const messages = [...editTurns, prompt]
      const result = await api('/schemas/' + active.id + '/edit', 'POST', { base: active.revision, messages })
      setChatText('')
      if (result.questions) {
        setEditTurns(messages)
        setEditQuestions(result.questions)
        return
      }
      accept({ ...result, title: active.title })
      setEditTurns([])
      setEditQuestions([])
      setConversation(previous => [...previous, { prompt: messages.join('\n'), number: result.revision }])
      setInfo('JSON Patch применён. Новая версия сохранена.')
      await refresh(active.id)
    })
  }

  function validate() {
    task(async () => {
      await api('/validate', 'POST', { text })
      setInfo('Схема соответствует Draft 2020-12.')
    })
  }

  function save() {
    task(async () => {
      const result = await api('/schemas/' + active.id, 'PUT', { base: active.revision, text })
      accept({ ...result, title: active.title })
      clearChat()
      setInfo('Изменения сохранены в версии ' + result.revision + '.')
      await refresh(active.id)
    })
  }

  function restore() {
    task(async () => {
      const result = await api('/schemas/' + active.id + '/versions/' + active.number + '/restore',
        'POST', { base: active.revision })
      accept({ ...result, title: active.title })
      clearChat()
      setInfo('Версия ' + active.number + ' восстановлена как версия ' + result.revision + '.')
      await refresh(active.id)
    })
  }

  return <div className="shell">
    <header className="topbar">
      <Brand />
      <div className="top-actions"><Mode mode={user.mode} /><span className="user-name">{user.login}</span>
        <button title="Выйти" aria-label="Выйти" className="icon-button" disabled={busy} onClick={() => {
          if (canLeave()) task(async () => { await api('/logout', 'POST'); onExit() })
        }}><LogOut size={18} /></button>
      </div>
    </header>
    <aside className="sidebar">
      <button className="primary full" disabled={busy} onClick={newSchema}><Plus size={18} /> Новая схема</button>
      <div className="sidebar-label">Мои схемы</div>
      {items.length === 0 && <p className="sidebar-empty">Здесь появятся сохранённые схемы.</p>}
      <nav aria-label="Мои схемы">
        {items.map(item => <button key={item.id} className={'schema-link ' + (active?.id === item.id ? 'current' : '')}
          disabled={busy} onClick={() => open(item.id)}>
          <FileJson size={17} /><span>{item.title}<small>Версия {item.revision}</small></span>
        </button>)}
      </nav>
    </aside>
    <main className={'workspace ' + (active ? 'has-schema' : '')}>
      {!active ? <div className="new-layout">
        <div className="page-icon"><Sparkles size={25} /></div>
        <h1>Новая JSON-схема</h1>
        <p className="subtitle">Опишите поля, типы и ограничения. Готовая схема откроется в редакторе.</p>
        <form className="generation-form" onSubmit={generate}>
          <label>Название<input value={title} onChange={event => setTitle(event.target.value)} required maxLength={90}
            placeholder="Например, Заказ" disabled={busy} /></label>
          <Questions questions={genQuestions} />
          <label>{genQuestions.length ? 'Уточнение' : 'Описание'}
            <textarea value={description} onChange={event => setDescription(event.target.value)}
              placeholder={genQuestions.length ? 'Ответьте на вопрос помощника' : 'Какие данные должна описывать схема?'}
              rows={5} required maxLength={4000} disabled={busy} />
          </label>
          <Feedback error={error} info={info} />
          <div className="form-actions">
            {genQuestions.length ? <button type="button" disabled={busy} onClick={() => {
              setGenTurns([]); setGenQuestions([]); setDescription('')
            }}>Начать заново</button> : <button type="button" disabled={busy} onClick={() => {
              setTitle('Заказ'); setDescription(EXAMPLE)
            }}>Подставить пример</button>}
            <button type="submit" className="primary" disabled={busy || !title.trim() || !description.trim()}>
              {busy ? <LoaderCircle className="spin" size={17} /> : <Sparkles size={17} />}
              {genQuestions.length ? 'Отправить уточнение' : 'Сгенерировать'}
            </button>
          </div>
        </form>
      </div> : <>
        <div className="document-column">
          <div className="document-heading">
            <div className="page-icon small"><FileJson size={22} /></div>
            <div><h1>{active.title}</h1><p>Версия {active.number}{historical ? ' · просмотр истории' : dirty ? ' · есть несохранённые изменения' : ' · текущая'}</p></div>
          </div>
          <Feedback error={error} info={info} />
          <div className="document-card">
            <div className="tabs" aria-label="Раздел схемы">
              <button className={tab === 'editor' ? 'active-tab' : ''} disabled={busy} onClick={() => setTab('editor')}><Code2 size={17} /> Редактор</button>
              <button className={tab === 'history' ? 'active-tab' : ''} disabled={busy} onClick={() => setTab('history')}><History size={16} /> История</button>
            </div>
            {tab === 'editor' ? <>
              <Editor key={active.id + ':' + active.number} text={text} readOnly={historical || busy} onChange={setText} />
              <div className="editor-actions">
                {historical && <button disabled={busy} onClick={() => open(active.id)}>Текущая версия</button>}
                <button disabled={busy} onClick={validate}><CheckCircle2 size={16} /> Проверить</button>
                {historical ? <button className="primary" disabled={busy} onClick={restore}><RotateCcw size={16} /> Восстановить</button>
                  : <button className="primary" disabled={busy || !dirty} onClick={save}><Save size={16} /> Сохранить</button>}
              </div>
            </> : <HistoryList history={history} active={active.number} onView={number => open(active.id, number)} busy={busy} />}
          </div>
        </div>
        <section className="assistant-panel" aria-label="Чат для редактирования">
          <header><PanelRight size={18} /><h2>Чат со схемой</h2></header>
          <div className="conversation">
            {conversation.length === 0 && <p className="muted">Опишите изменение. Помощник сформирует JSON Patch и сохранит новую версию.</p>}
            {conversation.map(item => <div key={item.number}>
              <p className="message user-message">{item.prompt}</p>
              <div className="message assistant-message"><CheckCircle2 size={16} />Сохранена версия {item.number}.</div>
            </div>)}
            <Questions questions={editQuestions} />
          </div>
          <form onSubmit={edit}>
            {(dirty || historical) && <p className="muted">
              {historical ? 'Откройте текущую версию для правки в чате.' : 'Сначала сохраните ручные изменения.'}
            </p>}
            {!editQuestions.length && !conversation.length && <button type="button" className="example"
              disabled={busy || dirty || historical} onClick={() => setChatText(EDIT_EXAMPLE)}>Подставить пример</button>}
            {editQuestions.length > 0 && <button type="button" className="example" disabled={busy}
              onClick={() => { setEditTurns([]); setEditQuestions([]); setChatText('') }}>Сбросить уточнения</button>}
            <div className="chat-input">
              <textarea aria-label="Сообщение для помощника" rows={3} value={chatText} required maxLength={4000}
                disabled={busy || dirty || historical} onChange={event => setChatText(event.target.value)}
                placeholder="Напишите, что изменить…" />
              <button className="primary icon-button" type="submit" title="Применить правку" aria-label="Применить правку"
                disabled={busy || dirty || historical || !chatText.trim()}>
                {busy ? <LoaderCircle className="spin" size={18} /> : <ArrowUp size={18} />}
              </button>
            </div>
          </form>
        </section>
      </>}
    </main>
  </div>
}

function App() {
  const [user, setUser] = useState(null)
  const [mode, setMode] = useState('demo')
  const [loading, setLoading] = useState(true)
  useEffect(() => {
    api('/me').then(setUser).catch(() => api('/status').then(status => setMode(status.mode)).catch(() => {}))
      .finally(() => setLoading(false))
  }, [])
  if (loading) return <div className="loading" role="status"><LoaderCircle className="spin" size={22} /> Загрузка</div>
  return user ? <Workspace user={user} onExit={() => { setMode(user.mode); setUser(null) }} />
    : <Auth mode={mode} onLogin={setUser} />
}

createRoot(document.getElementById('root')).render(<App />)
