import {EmptyWorkspace} from "./EmptyWorkspace";
import layout from "./EditorScene.module.css";
import styles from "./TrackLoading.module.css";

/** Cover the viewport until its first track frame. The workspace wrapper also works before the 3D module arrives. */
export function TrackLoading({title, workspace = false}: {title: string; workspace?: boolean}) {
  const screen = <div className={`${layout.scene} ${styles.screen}`} role="status" aria-label="Opening track">
    <EmptyWorkspace />
    <div className={styles.caption}>
      <span className={styles.label}>Opening track</span>
      <strong className={styles.title}>{title}</strong>
    </div>
  </div>;
  return workspace ? <div className={layout.layout}>{screen}</div> : screen;
}
