import { useState } from "react";
import { Panel } from "../../components/Primitives";
import { readStored, writeStored } from "../../i18n";
import { useI18n } from "../../i18n/I18nContext";
import { fileUrl, formatBytes } from "./urls";

interface FileRow {
  path: string;
  size: number;
}

export function FilesPanel({ runName, files }: { runName: string; files: FileRow[] }) {
  const { t } = useI18n();
  const [view, setView] = useState<"grid" | "list">(() =>
    readStored("flowwright.console.filesview") === "list" ? "list" : "grid",
  );

  function applyMode(mode: "grid" | "list") {
    setView(mode);
    writeStored("flowwright.console.filesview", mode);
  }

  const toggle = (
    <div className="file-view-toggle">
      <button
        type="button"
        className={`pill file-view-btn${view === "grid" ? " active" : ""}`}
        data-files-view="grid"
        title={t("Grid view")}
        aria-label={t("Grid view")}
        onClick={() => applyMode("grid")}
      >
        {t("Grid")}
      </button>
      <button
        type="button"
        className={`pill file-view-btn${view === "list" ? " active" : ""}`}
        data-files-view="list"
        title={t("List view")}
        aria-label={t("List view")}
        onClick={() => applyMode("list")}
      >
        {t("List")}
      </button>
    </div>
  );

  const body =
    files.length === 0 ? (
      <div className="empty">{t("This run wrote no files.")}</div>
    ) : view === "list" ? (
      <div className="file-list">
        {files.map((file) => {
          const url = fileUrl(runName, file.path);
          const suffix = file.path.includes(".") ? file.path.split(".").pop()!.toUpperCase() : "FILE";
          return (
            <a key={file.path} className="file-row" href={url} target="_blank" rel="noopener">
              {/\.(png|bmp|jpe?g|webp)$/i.test(file.path) ? (
                <img className="file-thumb" src={url} alt={file.path} loading="lazy" />
              ) : (
                <span className="file-kind-badge">{suffix}</span>
              )}
              <span className="file-row-name mono">{file.path}</span>
              <span className="file-row-size mono">{formatBytes(file.size)}</span>
            </a>
          );
        })}
      </div>
    ) : (
      <div className="file-grid">
        {files.map((file) => {
          const url = fileUrl(runName, file.path);
          const suffix = file.path.includes(".") ? file.path.split(".").pop()!.toUpperCase() : "FILE";
          return (
            <a key={file.path} className="file-card" href={url} target="_blank" rel="noopener">
              {/\.(png|bmp|jpe?g|webp)$/i.test(file.path) ? (
                <img src={url} alt={file.path} loading="lazy" />
              ) : (
                <span className="file-kind">{suffix}</span>
              )}
              <span className="file-name">{file.path}</span>
              <span className="file-size">{formatBytes(file.size)}</span>
            </a>
          );
        })}
      </div>
    );

  return (
    <Panel title="Files" hint={t("{count} artifact(s)", { count: files.length })} flush actions={toggle}>
      <div className="files-view-body">{body}</div>
    </Panel>
  );
}
