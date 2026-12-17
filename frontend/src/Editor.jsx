import React, { useEffect, useRef } from 'react'
import { basicSetup, EditorView } from 'codemirror'
import { Compartment, EditorState } from '@codemirror/state'
import { json } from '@codemirror/lang-json'

const theme = EditorView.theme({
  '&': { height: '100%', fontSize: '13px', color: '#232b28' },
  '.cm-scroller': {
    fontFamily: '"Cascadia Code", Consolas, monospace',
    lineHeight: '1.65',
  },
  '.cm-content': { padding: '16px 0' },
  '.cm-line': { paddingLeft: '14px' },
  '.cm-gutters': { background: '#f7f8f5', borderRight: '1px solid #e8ebe3', color: '#6e786f' },
  '.cm-activeLine': { backgroundColor: '#f4f7f2' },
  '.cm-activeLineGutter': { backgroundColor: '#eaf2e6' },
  '&.cm-focused': { outline: 'none' },
})

/** CodeMirror хранит ввод и undo, React хранит рабочий текст и номер снимка. */
export default function Editor({ text, readOnly, onChange }) {
  const element = useRef(null)
  const editor = useRef(null)
  const editable = useRef(new Compartment())
  const updating = useRef(false)
  const callback = useRef(onChange)
  callback.current = onChange

  useEffect(() => {
    const view = new EditorView({
      parent: element.current,
      doc: text,
      extensions: [
        basicSetup, json(), theme, EditorView.lineWrapping,
        editable.current.of(EditorState.readOnly.of(readOnly)),
        EditorView.contentAttributes.of({ 'aria-label': 'Редактор JSON-схемы' }),
        EditorView.updateListener.of(update => {
          if (update.docChanged && !updating.current) callback.current(update.state.doc.toString())
        }),
      ],
    })
    editor.current = view
    return () => view.destroy()
  }, [])

  useEffect(() => {
    const view = editor.current
    if (text !== view.state.doc.toString()) {
      updating.current = true
      view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text } })
      updating.current = false
    }
  }, [text])

  useEffect(() => {
    editor.current.dispatch({ effects: editable.current.reconfigure(EditorState.readOnly.of(readOnly)) })
  }, [readOnly])

  return <div className="editor-host" ref={element} />
}
