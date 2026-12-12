import {useCallback, useEffect, useRef, useState} from "react";
import styles from "./ToolToasts.module.css";

const SHOWN_MS = 3000; // Reading time for feedback after a click. Pending work follows its own lifetime.

/** The newest tool message replaces the previous one in the same place. */
export function useToolToasts() {
  const [shown, setShown] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const show = useCallback((text: string) => {
    clearTimeout(timer.current);
    setShown(text);
    timer.current = setTimeout(() => setShown(null), SHOWN_MS);
  }, []);
  useEffect(() => () => clearTimeout(timer.current), []);
  return {shown, show};
}

export function ToolProgress({label}: {label: string}) {
  return <><span className={styles.spinner} role="progressbar" aria-label={label} />{label}</>;
}

export function ToolToasts({shown, progress}: {shown: string | null; progress: string | null}) {
  if (!shown && !progress) return null;
  return (
    <div id="edit-tool-toasts" className={styles.stack} role="status" aria-live="polite">
      {shown && <p className={styles.toast}>{shown}</p>}
      {progress && <p className={styles.toast}><ToolProgress label={progress} /></p>}
    </div>
  );
}
