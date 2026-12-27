import { useEffect, useRef } from "react";
import { basicSetup } from "codemirror";
import { python } from "@codemirror/lang-python";
import { EditorState } from "@codemirror/state";
import { EditorView } from "@codemirror/view";

type CodeEditorProps = {
  value: string;
  onChange: (value: string) => void;
  readOnly?: boolean;
};

export default function CodeEditor({ value, onChange, readOnly = false }: CodeEditorProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const viewRef = useRef<EditorView | null>(null);
  const onChangeRef = useRef(onChange);

  useEffect(() => {
    onChangeRef.current = onChange;
  }, [onChange]);

  useEffect(() => {
    const parent = hostRef.current;
    if (!parent) return;

    const view = new EditorView({
      doc: value,
      extensions: [
        basicSetup,
        python(),
        EditorState.readOnly.of(readOnly),
        EditorView.editable.of(!readOnly),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) onChangeRef.current(update.state.doc.toString());
        }),
        EditorView.theme({
          "&": { height: "100%", backgroundColor: "#111a24", color: "#dce6f0" },
          ".cm-scroller": { overflow: "auto", fontFamily: "'Cascadia Code', Consolas, monospace" },
          ".cm-content": { caretColor: "#9ce4df", padding: "12px 0" },
          ".cm-gutters": { backgroundColor: "#151f2a", color: "#718397", border: "none" },
          ".cm-activeLine": { backgroundColor: "#1a2936" },
          ".cm-activeLineGutter": { backgroundColor: "#1a2936" },
          ".cm-cursor": { borderLeftColor: "#9ce4df" },
          "&.cm-focused": { outline: "none" },
          ".cm-selectionBackground, ::selection": { backgroundColor: "#28465b" },
        }),
      ],
      parent,
    });
    viewRef.current = view;

    return () => {
      view.destroy();
      viewRef.current = null;
    };
    // The editor instance is created once per mounted panel. External value
    // changes are synchronized by the separate effect below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [readOnly]);

  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    const current = view.state.doc.toString();
    if (current === value) return;
    view.dispatch({
      changes: { from: 0, to: view.state.doc.length, insert: value },
    });
  }, [value]);

  return <div className="code-editor-host" ref={hostRef} />;
}
