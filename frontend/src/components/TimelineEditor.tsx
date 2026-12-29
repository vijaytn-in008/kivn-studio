import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  Copy,
  Download,
  Film,
  Image as ImageIcon,
  Plus,
  RotateCcw,
  Save,
  Scissors,
  Trash2,
  Volume2,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { apiGet, apiSend, ProjectItem } from "../api";

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;

export interface VideoSeg {
  id: string;
  clip_id: number;
  scene_number: number;
  label: string;
  file_path: string;
  source_duration_ms: number;
  in_ms: number;
  out_ms: number;
  start_ms: number;
  volume: number;
  greyscale?: boolean;
  fit_mode?: "crop_fill" | "brand_frame" | "blur_bg" | "split_stack";
}

export interface AudioSeg {
  id: string;
  track: "voiceover" | "music";
  label: string;
  file_path: string;
  source_duration_ms: number;
  in_ms: number;
  out_ms: number;
  start_ms: number;
  volume: number;
  greyscale?: boolean;
  fit_mode?: "crop_fill" | "brand_frame" | "blur_bg" | "split_stack";
}

type SelectedRef = { kind: "video" | "audio"; id: string } | null;

function fmtMs(ms: number): string {
  const clamped = Math.max(0, Math.round(ms));
  const m = Math.floor(clamped / 60000);
  const s = Math.floor((clamped % 60000) / 1000);
  const rem = clamped % 1000;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}.${String(rem).padStart(3, "0")}`;
}

function repackVideo(segs: VideoSeg[]): VideoSeg[] {
  let cursor = 0;
  return segs.map((s) => {
    const dur = Math.max(100, s.out_ms - s.in_ms);
    const out = { ...s, start_ms: cursor };
    cursor += dur;
    return out;
  });
}

export function TimelineEditor({
  project,
  editState,
  preset,
  styleGrade,
  applyBranding,
  burnSubtitles,
  greyscaleMemeStock = false,
  normAudio,
  fadeSec,
  includeDisclaimer,
  disclaimerText,
  disclaimerSec,
  onRendered,
  onNotice,
}: {
  project: ProjectItem;
  editState: any;
  preset: string;
  styleGrade: string;
  applyBranding: boolean;
  burnSubtitles: boolean;
  greyscaleMemeStock?: boolean;
  normAudio: boolean;
  fadeSec: number;
  includeDisclaimer: boolean;
  disclaimerText: string;
  disclaimerSec: number;
  onRendered: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [videoSegs, setVideoSegs] = useState<VideoSeg[]>([]);
  const [audioSegs, setAudioSegs] = useState<AudioSeg[]>([]);
  const [selected, setSelected] = useState<SelectedRef>(null);
  const [playheadMs, setPlayheadMs] = useState<number>(0);
  const [pxPerSec, setPxPerSec] = useState<number>(48);
  const [busy, setBusy] = useState<string | null>(null);
  const [previewMode, setPreviewMode] = useState<"rendered" | "clip">("rendered");
  const [keepClipAudio, setKeepClipAudio] = useState<boolean>(false);
  const rulerRef = useRef<HTMLDivElement | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const monitorRef = useRef<HTMLVideoElement | null>(null);

  const loadTimeline = useCallback(
    async (reset = false) => {
      try {
        const res = await apiGet<any>(`/api/editing/projects/${project.id}/timeline${reset ? "?reset=true" : ""}`);
        setVideoSegs(repackVideo(res.video_segments || []));
        setAudioSegs(res.audio_segments || []);
        setKeepClipAudio(Boolean(res.keep_clip_audio));
        if (reset) {
          setSelected(null);
          setPlayheadMs(0);
          onNotice("info", "Timeline reset from verified Production clips & attached audio.");
        }
      } catch (err) {
        onNotice("error", err instanceof Error ? err.message : String(err));
      }
    },
    [onNotice, project.id]
  );

  useEffect(() => {
    void loadTimeline(false);
  }, [loadTimeline]);

  const totalMs = useMemo(() => {
    const vEnd = videoSegs.reduce((mx, s) => Math.max(mx, s.start_ms + (s.out_ms - s.in_ms)), 0);
    const aEnd = audioSegs.reduce((mx, s) => Math.max(mx, s.start_ms + (s.out_ms - s.in_ms)), 0);
    return Math.max(5000, vEnd, aEnd) + 2000;
  }, [audioSegs, videoSegs]);

  const timelineWidthPx = Math.max(600, Math.ceil((totalMs / 1000) * pxPerSec));

  const ticks = useMemo(() => {
    const stepMs = pxPerSec >= 140 ? 250 : pxPerSec >= 75 ? 500 : pxPerSec >= 35 ? 1000 : 2000;
    const arr: number[] = [];
    for (let t = 0; t <= totalMs; t += stepMs) arr.push(t);
    return { stepMs, arr };
  }, [pxPerSec, totalMs]);

  const selectedVideo =
    selected?.kind === "video" ? videoSegs.find((s) => s.id === selected.id) ?? null : null;
  const selectedAudio =
    selected?.kind === "audio" ? audioSegs.find((s) => s.id === selected.id) ?? null : null;

  const setPlayheadFromClientX = (clientX: number) => {
    const el = rulerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const x = Math.max(0, Math.min(timelineWidthPx, clientX - rect.left));
    const ms = Math.round((x / pxPerSec) * 1000);
    setPlayheadMs(ms);
    if (monitorRef.current && previewMode === "rendered" && editState?.has_render) {
      const targetSec = ms / 1000;
      if (isFinite(monitorRef.current.duration) && targetSec <= monitorRef.current.duration) {
        monitorRef.current.currentTime = targetSec;
      }
    }
  };

  const startScrub = (e: React.PointerEvent<HTMLDivElement>) => {
    setPlayheadFromClientX(e.clientX);
    const onMove = (ev: PointerEvent) => setPlayheadFromClientX(ev.clientX);
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  const startTrimDrag = (
    e: React.PointerEvent,
    kind: "video" | "audio",
    segId: string,
    edge: "left" | "right"
  ) => {
    e.stopPropagation();
    setSelected({ kind, id: segId });
    const startX = e.clientX;
    const orig =
      kind === "video"
        ? videoSegs.find((s) => s.id === segId)
        : audioSegs.find((s) => s.id === segId);
    if (!orig) return;
    const origIn = orig.in_ms;
    const origOut = orig.out_ms;
    const origStart = orig.start_ms;
    const maxSrc = orig.source_duration_ms;

    const onMove = (ev: PointerEvent) => {
      const deltaMs = Math.round(((ev.clientX - startX) / pxPerSec) * 1000);
      if (kind === "video") {
        setVideoSegs((prev) =>
          repackVideo(
            prev.map((s) => {
              if (s.id !== segId) return s;
              if (edge === "left") {
                const nextIn = Math.max(0, Math.min(origOut - 100, origIn + deltaMs));
                return { ...s, in_ms: nextIn };
              }
              const nextOut = Math.max(origIn + 100, Math.min(maxSrc, origOut + deltaMs));
              return { ...s, out_ms: nextOut };
            })
          )
        );
      } else {
        setAudioSegs((prev) =>
          prev.map((s) => {
            if (s.id !== segId) return s;
            if (edge === "left") {
              const nextIn = Math.max(0, Math.min(origOut - 100, origIn + deltaMs));
              const shift = nextIn - origIn;
              return { ...s, in_ms: nextIn, start_ms: Math.max(0, origStart + shift) };
            }
            const nextOut = Math.max(origIn + 100, Math.min(maxSrc, origOut + deltaMs));
            return { ...s, out_ms: nextOut };
          })
        );
      }
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  const startAudioMove = (e: React.PointerEvent, segId: string) => {
    e.stopPropagation();
    setSelected({ kind: "audio", id: segId });
    const startX = e.clientX;
    const orig = audioSegs.find((s) => s.id === segId);
    if (!orig) return;
    const origStart = orig.start_ms;
    const onMove = (ev: PointerEvent) => {
      const deltaMs = Math.round(((ev.clientX - startX) / pxPerSec) * 1000);
      const nextStart = Math.max(0, origStart + deltaMs);
      setAudioSegs((prev) => prev.map((s) => (s.id === segId ? { ...s, start_ms: nextStart } : s)));
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  const splitAtPlayhead = () => {
    if (!selected) {
      onNotice("warn", "Click a video or audio clip on the timeline first, then split at the playhead.");
      return;
    }
    if (selected.kind === "video") {
      const seg = videoSegs.find((s) => s.id === selected.id);
      if (!seg) return;
      const segEnd = seg.start_ms + (seg.out_ms - seg.in_ms);
      if (playheadMs <= seg.start_ms + 100 || playheadMs >= segEnd - 100) {
        onNotice("warn", "Move the blue playhead inside the selected clip before splitting.");
        return;
      }
      const cutSourceMs = seg.in_ms + (playheadMs - seg.start_ms);
      const left: VideoSeg = { ...seg, out_ms: cutSourceMs };
      const right: VideoSeg = {
        ...seg,
        id: `v-${seg.clip_id}-${Date.now()}`,
        label: `${seg.label} (pt 2)`,
        in_ms: cutSourceMs,
      };
      const idx = videoSegs.findIndex((s) => s.id === seg.id);
      const next = [...videoSegs];
      next.splice(idx, 1, left, right);
      setVideoSegs(repackVideo(next));
      setSelected({ kind: "video", id: right.id });
      onNotice("ok", `Split ${seg.label} at ${fmtMs(playheadMs)}.`);
    } else {
      const seg = audioSegs.find((s) => s.id === selected.id);
      if (!seg) return;
      const segEnd = seg.start_ms + (seg.out_ms - seg.in_ms);
      if (playheadMs <= seg.start_ms + 100 || playheadMs >= segEnd - 100) {
        onNotice("warn", "Move the blue playhead inside the selected audio clip before splitting.");
        return;
      }
      const cutSourceMs = seg.in_ms + (playheadMs - seg.start_ms);
      const left: AudioSeg = { ...seg, out_ms: cutSourceMs };
      const right: AudioSeg = {
        ...seg,
        id: `a-${seg.track}-${Date.now()}`,
        label: `${seg.label} (pt 2)`,
        in_ms: cutSourceMs,
        start_ms: playheadMs,
      };
      setAudioSegs((prev) => prev.flatMap((s) => (s.id === seg.id ? [left, right] : [s])));
      setSelected({ kind: "audio", id: right.id });
      onNotice("ok", `Split ${seg.label} at ${fmtMs(playheadMs)}.`);
    }
  };

  const duplicateSelected = () => {
    if (!selected) return;
    if (selected.kind === "video") {
      const idx = videoSegs.findIndex((s) => s.id === selected.id);
      if (idx < 0) return;
      const orig = videoSegs[idx];
      const clone: VideoSeg = {
        ...orig,
        id: `v-${orig.clip_id}-${Date.now()}`,
        label: `${orig.label} (copy)`,
      };
      const next = [...videoSegs];
      next.splice(idx + 1, 0, clone);
      setVideoSegs(repackVideo(next));
      setSelected({ kind: "video", id: clone.id });
      onNotice("ok", `Duplicated ${orig.label}.`);
    } else {
      const orig = audioSegs.find((s) => s.id === selected.id);
      if (!orig) return;
      const dur = orig.out_ms - orig.in_ms;
      const clone: AudioSeg = {
        ...orig,
        id: `a-${orig.track}-${Date.now()}`,
        label: `${orig.label} (copy)`,
        start_ms: orig.start_ms + dur + 150,
      };
      setAudioSegs((prev) => [...prev, clone]);
      setSelected({ kind: "audio", id: clone.id });
      onNotice("ok", `Duplicated ${orig.label}.`);
    }
  };

  const deleteSelected = () => {
    if (!selected) return;
    if (selected.kind === "video") {
      setVideoSegs((prev) => repackVideo(prev.filter((s) => s.id !== selected.id)));
    } else {
      setAudioSegs((prev) => prev.filter((s) => s.id !== selected.id));
    }
    setSelected(null);
    onNotice("info", "Removed segment from timeline (source file stays safe on disk).");
  };

  const moveVideo = (dir: -1 | 1) => {
    if (!selectedVideo) return;
    const idx = videoSegs.findIndex((s) => s.id === selectedVideo.id);
    const target = idx + dir;
    if (target < 0 || target >= videoSegs.length) return;
    const next = [...videoSegs];
    const [item] = next.splice(idx, 1);
    next.splice(target, 0, item);
    setVideoSegs(repackVideo(next));
  };

  const saveTimeline = async () => {
    setBusy("save");
    try {
      await apiSend(`/api/editing/projects/${project.id}/timeline`, "PUT", {
        video_segments: videoSegs,
        audio_segments: audioSegs,
        keep_clip_audio: keepClipAudio,
      });
      onNotice("ok", `Saved timeline (${videoSegs.length} video, ${audioSegs.length} audio segment(s)).`);
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const fillSilentScenes = async () => {
    setBusy("fill-silent");
    try {
      onNotice("info", "Scanning clips for silence and generating Kokoro audio only for silent scenes...");
      const res = await apiSend<any>(`/api/editing/projects/${project.id}/fill-silent-voiceover`, "POST", {});
      const nums = (res.filled_scenes || []).map((s: any) => `S${s.scene_number}`).join(", ");
      setKeepClipAudio(Boolean(res.keep_clip_audio));
      setAudioSegs(res.audio_segments || []);
      onNotice(
        nums ? "ok" : "info",
        nums
          ? `Added Kokoro voiceover strictly for silent scene(s): ${nums} (speaking Flow clips preserved)! Click Render Timeline.`
          : "All clips already contain audible speech — no silent scenes detected."
      );
      await onRendered();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const renderTimeline = async () => {
    setBusy("render");
    try {
      onNotice("info", "Rendering exact timeline with FFmpeg...");
      const res = await apiSend<any>(`/api/editing/projects/${project.id}/render-timeline`, "POST", {
        video_segments: videoSegs,
        audio_segments: audioSegs,
        keep_clip_audio: keepClipAudio,
        preset_name: preset,
        style_grade: styleGrade,
        apply_branding: applyBranding,
        burn_subtitles: burnSubtitles,
        greyscale_meme_stock: greyscaleMemeStock,
        normalize_audio: normAudio,
        transition_fade_sec: fadeSec,
        include_disclaimer: includeDisclaimer,
        disclaimer_text: disclaimerText,
        disclaimer_duration_sec: disclaimerSec,
      });
      setPreviewMode("rendered");
      onNotice(
        res.qa_report?.overall === "FAIL" ? "warn" : "ok",
        `Timeline rendered (${res.width}×${res.height}, ${res.duration_sec}s) • QA: ${res.qa_report?.overall}!`
      );
      await onRendered();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const wireEditedAudio = async () => {
    setBusy("bounce");
    try {
      const res = await apiSend<any>(`/api/editing/projects/${project.id}/export-timeline-audio`, "POST", {
        video_segments: videoSegs,
        audio_segments: audioSegs,
      });
      onNotice("ok", `Exported & wired edited audio (${res.duration_sec}s) → saved for future renders!`);
      await onRendered();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const addMediaToTrack = async (track: "video" | "voiceover" | "music", file: File) => {
    setBusy(`add-${track}`);
    try {
      const fd = new FormData();
      fd.append("track", track);
      fd.append("file", file);
      fd.append("image_duration_sec", "2.5");
      const res = await fetch(`/api/editing/projects/${project.id}/upload-timeline-media`, {
        method: "POST",
        body: fd,
      });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      if (track === "video") {
        const seg: VideoSeg = data.segment;
        setVideoSegs((prev) => repackVideo([...prev, seg]));
        setSelected({ kind: "video", id: seg.id });
        onNotice("ok", `Added '${seg.label}' (${(seg.source_duration_ms / 1000).toFixed(2)}s) to Video Clips! Click Save or Render Timeline.`);
      } else {
        const seg: AudioSeg = { ...data.segment, start_ms: playheadMs };
        setAudioSegs((prev) => [...prev, seg]);
        setSelected({ kind: "audio", id: seg.id });
        onNotice("ok", `Added '${seg.label}' (${(seg.source_duration_ms / 1000).toFixed(2)}s) to ${track} at ${fmtMs(playheadMs)}!`);
      }
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const voSegs = audioSegs.filter((a) => a.track === "voiceover");
  const musSegs = audioSegs.filter((a) => a.track === "music");
  const playheadLeftPx = Math.round((playheadMs / 1000) * pxPerSec);
  const selectedVideoSrc = selectedVideo
    ? selectedVideo.clip_id > 0
      ? `/api/flow/clips/${selectedVideo.clip_id}/file?v=${encodeURIComponent(selectedVideo.file_path || String(selectedVideo.clip_id))}`
      : `/api/editing/media-file?path=${encodeURIComponent(selectedVideo.file_path)}`
    : "";
  const monitorSrc =
    previewMode === "clip" && selectedVideoSrc
      ? selectedVideoSrc
      : editState?.has_render
      ? `/api/editing/projects/${project.id}/render-file?t=${encodeURIComponent(editState.updated_at || "")}`
      : selectedVideoSrc;

  return (
    <div className="panel" style={{ padding: 12, display: "flex", flexDirection: "column", gap: 12 }}>
      {/* TOP MONITOR STAGE (Classic NLE Preview Above Tracks) */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "minmax(220px, 340px) minmax(0, 1fr)",
          gap: 14,
          alignItems: "center",
          padding: 10,
          borderRadius: "var(--r-md)",
          background: "var(--obsidian)",
          border: "1px solid var(--border)",
        }}
      >
        <div style={{ display: "flex", flexDirection: "column", gap: 6, alignItems: "center" }}>
          {monitorSrc ? (
            <video
              key={monitorSrc}
              ref={monitorRef}
              controls
              src={monitorSrc}
              onTimeUpdate={() => {
                if (monitorRef.current && previewMode === "rendered") {
                  setPlayheadMs(Math.round(monitorRef.current.currentTime * 1000));
                }
              }}
              style={{
                width: "100%",
                maxHeight: project.format === "long" ? 210 : 320,
                borderRadius: "var(--r-sm)",
                border: "1px solid var(--steel)",
                background: "#000",
              }}
            />
          ) : (
            <div
              style={{
                width: "100%",
                height: 180,
                borderRadius: "var(--r-sm)",
                border: "1px dashed var(--steel)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                fontSize: 12,
                color: "var(--text-muted)",
              }}
            >
              Select a clip or click Render Timeline
            </div>
          )}
          <div className="btn-row">
            <button
              className={`btn sm ${previewMode === "rendered" ? "primary" : ""}`}
              disabled={!editState?.has_render}
              onClick={() => setPreviewMode("rendered")}
            >
              Rendered Output (With Audio)
            </button>
            <button
              className={`btn sm ${previewMode === "clip" ? "primary" : ""}`}
              disabled={!selectedVideo}
              onClick={() => setPreviewMode("clip")}
              title="Plays the raw Flow clip — Scenes 2–5 are originally silent until mixed in Rendered Output"
            >
              Raw Clip (No Mix)
            </button>
          </div>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
            <strong style={{ color: "var(--ivory)", fontSize: 14 }}>Preview &amp; Export Stage</strong>
            <div className="btn-row">
              <span className="badge info mono tabular">{fmtMs(playheadMs)}</span>
              {editState?.qa_report?.width && (
                <span className="badge tabular">{editState.qa_report.width}×{editState.qa_report.height}</span>
              )}
              {editState?.qa_report?.duration_sec && (
                <span className="badge tabular">{editState.qa_report.duration_sec}s</span>
              )}
            </div>
          </div>

          <div className="btn-row" style={{ flexWrap: "wrap" }}>
            <button className="btn primary" disabled={busy !== null} onClick={() => void renderTimeline()}>
              <Film size={14} /> {busy === "render" ? "Rendering..." : "Render Timeline (FFmpeg)"}
            </button>
            <button
              className="btn"
              disabled={busy !== null}
              onClick={() => void fillSilentScenes()}
              title="Automatically finds silent Flow clips (e.g. Scenes 2 & 3) and generates Kokoro audio ONLY for those timestamps while keeping Flow speech on other scenes"
            >
              <Volume2 size={13} /> {busy === "fill-silent" ? "Filling silent scenes..." : "Fill Silent Scenes Only (Kokoro)"}
            </button>
            <button
              className="btn"
              disabled={busy !== null || audioSegs.length === 0}
              onClick={() => void wireEditedAudio()}
              title="Combines all trimmed/split/moved audio bars into one clean WAV and wires it as your saved voiceover for future renders"
            >
              <Volume2 size={13} /> {busy === "bounce" ? "Saving audio..." : "Save & Wire Edited Audio"}
            </button>
            <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12, color: "var(--silver)", cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={keepClipAudio}
                onChange={(e) => setKeepClipAudio(e.target.checked)}
              />
              Keep Flow Clip Audio (mix with Voiceover/Music)
            </label>
          </div>

          <div className="btn-row">
            {editState?.has_render && (
              <>
                <a
                  className="btn sm"
                  href={`/api/editing/projects/${project.id}/render-file?download=1`}
                  download
                >
                  <Download size={12} /> Download Video (MP4)
                </a>
                <a
                  className="btn sm"
                  href={`/api/editing/projects/${project.id}/extract-frame?at_sec=${(playheadMs / 1000).toFixed(2)}&download=1`}
                  download
                >
                  <ImageIcon size={12} /> HD Frame @ {(playheadMs / 1000).toFixed(1)}s (PNG)
                </a>
              </>
            )}
          </div>

          <div className="muted" style={{ fontSize: 11.5 }}>
            Scrubbing the blue ruler seeks the monitor directly • <strong>Save &amp; Wire Edited Audio</strong> locks your cut/trimmed audio into a reusable WAV for future renders.
          </div>
        </div>
      </div>

      {/* Toolbar */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
        <div className="btn-row" style={{ alignItems: "center" }}>
          <strong style={{ color: "var(--ivory)", fontSize: 13 }}>Visual Timeline Editor</strong>
          <span className="badge info mono tabular" style={{ fontSize: 11.5 }}>{fmtMs(playheadMs)}</span>
          <button className="btn sm" onClick={() => setPxPerSec((z) => Math.max(18, Math.round(z / 1.35)))} title="Zoom Out">
            <ZoomOut size={12} />
          </button>
          <input
            type="range"
            min={18}
            max={220}
            value={pxPerSec}
            onChange={(e) => setPxPerSec(Number(e.target.value))}
            style={{ width: 90 }}
            title="Timeline zoom (higher = millisecond precision)"
          />
          <button className="btn sm" onClick={() => setPxPerSec((z) => Math.min(220, Math.round(z * 1.35)))} title="Zoom In">
            <ZoomIn size={12} />
          </button>
        </div>

        <div className="btn-row">
          <button className="btn sm" onClick={splitAtPlayhead} disabled={!selected} title="Split selected clip or audio at playhead">
            <Scissors size={12} /> Split
          </button>
          <button className="btn sm" onClick={duplicateSelected} disabled={!selected} title="Duplicate selected clip or audio">
            <Copy size={12} /> Duplicate
          </button>
          <button className="btn danger sm" onClick={deleteSelected} disabled={!selected} title="Remove segment from timeline">
            <Trash2 size={12} /> Delete
          </button>
          <button className="btn sm" onClick={() => void loadTimeline(true)} disabled={busy !== null} title="Rebuild tracks from Production">
            <RotateCcw size={12} /> Reset
          </button>
          <button className="btn sm" onClick={() => void saveTimeline()} disabled={busy !== null}>
            <Save size={12} /> Save
          </button>
          <button className="btn primary sm" onClick={() => void renderTimeline()} disabled={busy !== null}>
            <Film size={12} /> {busy === "render" ? "Rendering..." : "Render Timeline"}
          </button>
        </div>
      </div>

      {/* Main Layout: Multi-track Gantt Timeline + Right Inspector */}
      <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) 248px", gap: 10, alignItems: "start" }}>
        {/* Tracks container */}
        <div
          style={{
            border: "1px solid var(--steel)",
            borderRadius: "var(--r-md)",
            background: "var(--obsidian)",
            overflow: "hidden",
            display: "flex",
          }}
        >
          {/* Fixed Left Track Headers */}
          <div style={{ width: 120, flexShrink: 0, borderRight: "1px solid var(--border)", background: "var(--carbon)" }}>
            <div style={{ height: 30, padding: "6px 10px", fontSize: 10.5, color: "var(--text-muted)", borderBottom: "1px solid var(--border)" }}>
              TRACKS
            </div>
            {[
              { key: "video" as const, name: "Video Clips", sub: `${videoSegs.length} seg`, color: "#7C66C4", h: 58, accept: ".mp4,.mov,.webm,.mkv,.png,.jpg,.jpeg,.webp", hint: "Add video or image (2.5s card)" },
              { key: "voiceover" as const, name: "Voiceover", sub: `${voSegs.length} seg`, color: "#3A9472", h: 52, accept: ".mp3,.wav,.m4a,.aac,.ogg,.flac", hint: "Add voiceover audio clip" },
              { key: "music" as const, name: "Music / SFX", sub: `${musSegs.length} seg`, color: "#B8863B", h: 46, accept: ".mp3,.wav,.m4a,.aac,.ogg,.flac", hint: "Add music or SFX clip" },
            ].map((tr) => (
              <div
                key={tr.name}
                style={{
                  height: tr.h,
                  padding: "4px 8px",
                  borderBottom: "1px solid var(--border-subtle)",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 4,
                  borderLeft: `3px solid ${tr.color}`,
                }}
              >
                <div style={{ display: "flex", flexDirection: "column", minWidth: 0 }}>
                  <span style={{ fontSize: 11, color: "var(--ivory)", fontWeight: 600, whiteSpace: "nowrap" }}>{tr.name}</span>
                  <span className="muted tabular" style={{ fontSize: 9.5 }}>{tr.sub}</span>
                </div>
                <label
                  title={tr.hint}
                  style={{
                    cursor: busy !== null ? "wait" : "pointer",
                    display: "inline-flex",
                    alignItems: "center",
                    justifyContent: "center",
                    width: 20,
                    height: 20,
                    borderRadius: 4,
                    border: "1px solid var(--steel)",
                    background: "var(--graphite)",
                    color: "var(--ivory)",
                    flexShrink: 0,
                  }}
                >
                  <Plus size={12} />
                  <input
                    type="file"
                    hidden
                    accept={tr.accept}
                    disabled={busy !== null}
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      e.currentTarget.value = "";
                      if (f) void addMediaToTrack(tr.key, f);
                    }}
                  />
                </label>
              </div>
            ))}
          </div>

          {/* Scrollable Timeline Canvas */}
          <div ref={scrollRef} style={{ flex: 1, overflowX: "auto", position: "relative" }}>
            <div style={{ width: timelineWidthPx, position: "relative", minHeight: 186 }}>
              {/* Millisecond Time Ruler */}
              <div
                ref={rulerRef}
                onPointerDown={startScrub}
                style={{
                  height: 30,
                  borderBottom: "1px solid var(--border)",
                  background: "var(--graphite)",
                  position: "relative",
                  cursor: "ew-resize",
                  userSelect: "none",
                }}
              >
                {ticks.arr.map((t) => {
                  const x = Math.round((t / 1000) * pxPerSec);
                  return (
                    <div
                      key={t}
                      style={{
                        position: "absolute",
                        left: x,
                        top: 0,
                        bottom: 0,
                        borderLeft: "1px solid var(--border-strong)",
                        paddingLeft: 3,
                        fontSize: 9.5,
                        color: "var(--text-muted)",
                        fontVariantNumeric: "tabular-nums",
                        lineHeight: "20px",
                        whiteSpace: "nowrap",
                      }}
                    >
                      {pxPerSec >= 75 ? `${(t / 1000).toFixed(2)}s` : `${(t / 1000).toFixed(0)}s`}
                    </div>
                  );
                })}
              </div>

              {/* Track 1: Video Clips */}
              <div style={{ height: 58, position: "relative", borderBottom: "1px solid var(--border-subtle)" }}>
                {videoSegs.map((s) => {
                  const durMs = Math.max(100, s.out_ms - s.in_ms);
                  const left = Math.round((s.start_ms / 1000) * pxPerSec);
                  const width = Math.max(26, Math.round((durMs / 1000) * pxPerSec));
                  const active = selected?.kind === "video" && selected.id === s.id;
                  return (
                    <div
                      key={s.id}
                      onClick={() => setSelected({ kind: "video", id: s.id })}
                      style={{
                        position: "absolute",
                        left,
                        width,
                        top: 7,
                        height: 44,
                        borderRadius: 5,
                        background: "linear-gradient(135deg, #4F4280 0%, #3A3360 100%)",
                        border: active ? "2px solid var(--ivory)" : "1px solid #7C66C4",
                        padding: "4px 10px",
                        cursor: "pointer",
                        overflow: "hidden",
                        display: "flex",
                        flexDirection: "column",
                        justifyContent: "center",
                        userSelect: "none",
                      }}
                      title={`${s.label} • ${(durMs / 1000).toFixed(3)}s (drag edges to trim)`}
                    >
                      <div
                        onPointerDown={(e) => startTrimDrag(e, "video", s.id, "left")}
                        style={{ position: "absolute", left: 0, top: 0, bottom: 0, width: 7, cursor: "ew-resize", background: active ? "rgba(241,240,237,0.35)" : "transparent" }}
                      />
                      <span style={{ fontSize: 11, fontWeight: 600, color: "#F1F0ED", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                        {s.greyscale ? "[B&W] " : ""}{s.label}
                      </span>
                      <span className="tabular" style={{ fontSize: 9.5, color: "#D1CAE8" }}>
                        {(durMs / 1000).toFixed(2)}s
                      </span>
                      <div
                        onPointerDown={(e) => startTrimDrag(e, "video", s.id, "right")}
                        style={{ position: "absolute", right: 0, top: 0, bottom: 0, width: 7, cursor: "ew-resize", background: active ? "rgba(241,240,237,0.35)" : "transparent" }}
                      />
                    </div>
                  );
                })}
              </div>

              {/* Track 2: Voiceover Audio */}
              <div style={{ height: 52, position: "relative", borderBottom: "1px solid var(--border-subtle)" }}>
                {voSegs.map((s) => {
                  const durMs = Math.max(100, s.out_ms - s.in_ms);
                  const left = Math.round((s.start_ms / 1000) * pxPerSec);
                  const width = Math.max(26, Math.round((durMs / 1000) * pxPerSec));
                  const active = selected?.kind === "audio" && selected.id === s.id;
                  return (
                    <div
                      key={s.id}
                      onPointerDown={(e) => startAudioMove(e, s.id)}
                      style={{
                        position: "absolute",
                        left,
                        width,
                        top: 7,
                        height: 38,
                        borderRadius: 5,
                        background: "linear-gradient(135deg, #275C48 0%, #1E4436 100%)",
                        border: active ? "2px solid var(--ivory)" : "1px solid #3A9472",
                        padding: "3px 10px",
                        cursor: "grab",
                        overflow: "hidden",
                        display: "flex",
                        flexDirection: "column",
                        justifyContent: "center",
                        userSelect: "none",
                      }}
                      title={`${s.label} • ${(durMs / 1000).toFixed(3)}s • vol ${Math.round(s.volume * 100)}% (drag to slide, edges to trim)`}
                    >
                      <div
                        onPointerDown={(e) => startTrimDrag(e, "audio", s.id, "left")}
                        style={{ position: "absolute", left: 0, top: 0, bottom: 0, width: 7, cursor: "ew-resize", background: active ? "rgba(241,240,237,0.35)" : "transparent" }}
                      />
                      <span style={{ fontSize: 10.5, fontWeight: 600, color: "#F1F0ED", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                        {s.label}
                      </span>
                      <span className="tabular" style={{ fontSize: 9.5, color: "#B8E3D2" }}>
                        {(durMs / 1000).toFixed(2)}s • {Math.round(s.volume * 100)}%
                      </span>
                      <div
                        onPointerDown={(e) => startTrimDrag(e, "audio", s.id, "right")}
                        style={{ position: "absolute", right: 0, top: 0, bottom: 0, width: 7, cursor: "ew-resize", background: active ? "rgba(241,240,237,0.35)" : "transparent" }}
                      />
                    </div>
                  );
                })}
              </div>

              {/* Track 3: Music / SFX */}
              <div style={{ height: 46, position: "relative" }}>
                {musSegs.map((s) => {
                  const durMs = Math.max(100, s.out_ms - s.in_ms);
                  const left = Math.round((s.start_ms / 1000) * pxPerSec);
                  const width = Math.max(26, Math.round((durMs / 1000) * pxPerSec));
                  const active = selected?.kind === "audio" && selected.id === s.id;
                  return (
                    <div
                      key={s.id}
                      onPointerDown={(e) => startAudioMove(e, s.id)}
                      style={{
                        position: "absolute",
                        left,
                        width,
                        top: 6,
                        height: 34,
                        borderRadius: 5,
                        background: "linear-gradient(135deg, #6E5126 0%, #4E391B 100%)",
                        border: active ? "2px solid var(--ivory)" : "1px solid #B8863B",
                        padding: "3px 10px",
                        cursor: "grab",
                        overflow: "hidden",
                        display: "flex",
                        alignItems: "center",
                        gap: 6,
                        userSelect: "none",
                      }}
                    >
                      <div
                        onPointerDown={(e) => startTrimDrag(e, "audio", s.id, "left")}
                        style={{ position: "absolute", left: 0, top: 0, bottom: 0, width: 7, cursor: "ew-resize" }}
                      />
                      <span style={{ fontSize: 10.5, fontWeight: 600, color: "#F1F0ED", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                        {s.label} ({Math.round(s.volume * 100)}%)
                      </span>
                      <div
                        onPointerDown={(e) => startTrimDrag(e, "audio", s.id, "right")}
                        style={{ position: "absolute", right: 0, top: 0, bottom: 0, width: 7, cursor: "ew-resize" }}
                      />
                    </div>
                  );
                })}
              </div>

              {/* Live Playhead Vertical Line */}
              <div
                style={{
                  position: "absolute",
                  top: 0,
                  bottom: 0,
                  left: playheadLeftPx,
                  width: 2,
                  background: "var(--ice-blue)",
                  pointerEvents: "none",
                  zIndex: 10,
                }}
              >
                <div style={{ width: 10, height: 10, marginLeft: -4, background: "var(--ice-blue)", borderRadius: "2px 2px 50% 50%" }} />
              </div>
            </div>
          </div>
        </div>

        {/* Right-Side Inspector (Exact Millisecond Controls) */}
        <div
          style={{
            border: "1px solid var(--border)",
            borderRadius: "var(--r-md)",
            background: "var(--carbon)",
            padding: 10,
            display: "flex",
            flexDirection: "column",
            gap: 8,
            minHeight: 186,
          }}
        >
          <strong style={{ color: "var(--ivory)", fontSize: 12 }}>Clip Inspector (ms)</strong>
          {!selectedVideo && !selectedAudio ? (
            <div className="muted" style={{ fontSize: 11.5 }}>
              Click any video or audio bar on the timeline to trim to the exact millisecond, adjust volume, split, duplicate, or reorder.
            </div>
          ) : selectedVideo ? (
            <>
              <div style={{ fontSize: 12, color: "var(--ice-blue)", fontWeight: 600 }}>{selectedVideo.label}</div>
              <div className="muted tabular" style={{ fontSize: 11 }}>
                Length: <strong>{selectedVideo.out_ms - selectedVideo.in_ms} ms</strong> ({((selectedVideo.out_ms - selectedVideo.in_ms) / 1000).toFixed(3)}s)
              </div>
              <label className="muted" style={{ fontSize: 11 }}>
                Trim In (ms)
                <input
                  className="input mono tabular"
                  type="number"
                  min={0}
                  max={selectedVideo.out_ms - 100}
                  step={50}
                  style={{ height: 26, fontSize: 12, marginTop: 2 }}
                  value={selectedVideo.in_ms}
                  onChange={(e) => {
                    const v = Math.max(0, Math.min(selectedVideo.out_ms - 100, Number(e.target.value) || 0));
                    setVideoSegs((prev) => repackVideo(prev.map((s) => (s.id === selectedVideo.id ? { ...s, in_ms: v } : s))));
                  }}
                />
              </label>
              <label className="muted" style={{ fontSize: 11 }}>
                Trim Out (ms)
                <input
                  className="input mono tabular"
                  type="number"
                  min={selectedVideo.in_ms + 100}
                  max={selectedVideo.source_duration_ms}
                  step={50}
                  style={{ height: 26, fontSize: 12, marginTop: 2 }}
                  value={selectedVideo.out_ms}
                  onChange={(e) => {
                    const v = Math.max(selectedVideo.in_ms + 100, Math.min(selectedVideo.source_duration_ms, Number(e.target.value) || selectedVideo.source_duration_ms));
                    setVideoSegs((prev) => repackVideo(prev.map((s) => (s.id === selectedVideo.id ? { ...s, out_ms: v } : s))));
                  }}
                />
              </label>
              <div className="btn-row">
                <button className="btn sm" onClick={() => moveVideo(-1)} title="Move earlier"><ArrowLeft size={12} /> Move</button>
                <button className="btn sm" onClick={() => moveVideo(1)} title="Move later">Move <ArrowRight size={12} /></button>
              </div>
              <label className="muted" style={{ fontSize: 11, marginTop: 4 }}>
                Ratio Fit Mode
                <select
                  className="input"
                  style={{ height: 26, fontSize: 11.5, marginTop: 2 }}
                  value={selectedVideo.fit_mode || "crop_fill"}
                  onChange={(e) => {
                    const fm = e.target.value as "crop_fill" | "brand_frame" | "blur_bg" | "split_stack";
                    setVideoSegs((prev) =>
                      prev.map((s) => (s.id === selectedVideo.id ? { ...s, fit_mode: fm } : s))
                    );
                  }}
                >
                  <option value="crop_fill">crop_fill (Native 9:16 Flow clip)</option>
                  <option value="brand_frame">brand_frame (#FFFFFF card on #F4F3EE paper)</option>
                  <option value="blur_bg">blur_bg (Blurred backdrop fill)</option>
                  <option value="split_stack">split_stack (Form comparison frame)</option>
                </select>
              </label>
              <label
                style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 11.5, color: "var(--silver)", cursor: "pointer", marginTop: 4 }}
                title="Apply FFmpeg hue=s=0 greyscale strictly to this clip (ideal for meme or stock interrupts)"
              >
                <input
                  type="checkbox"
                  checked={Boolean(selectedVideo.greyscale)}
                  onChange={(e) => {
                    const checked = e.target.checked;
                    setVideoSegs((prev) =>
                      prev.map((s) => (s.id === selectedVideo.id ? { ...s, greyscale: checked } : s))
                    );
                  }}
                />
                Greyscale / Sketch (hue=s=0)
              </label>
            </>
          ) : selectedAudio ? (
            <>
              <div style={{ fontSize: 12, color: "var(--success)", fontWeight: 600 }}>{selectedAudio.label}</div>
              <div className="muted tabular" style={{ fontSize: 11 }}>
                Length: <strong>{selectedAudio.out_ms - selectedAudio.in_ms} ms</strong> ({((selectedAudio.out_ms - selectedAudio.in_ms) / 1000).toFixed(3)}s)
              </div>
              <label className="muted" style={{ fontSize: 11 }}>
                Timeline Start (ms)
                <input
                  className="input mono tabular"
                  type="number"
                  min={0}
                  step={50}
                  style={{ height: 26, fontSize: 12, marginTop: 2 }}
                  value={selectedAudio.start_ms}
                  onChange={(e) => {
                    const v = Math.max(0, Number(e.target.value) || 0);
                    setAudioSegs((prev) => prev.map((s) => (s.id === selectedAudio.id ? { ...s, start_ms: v } : s)));
                  }}
                />
              </label>
              <label className="muted" style={{ fontSize: 11 }}>
                Trim In (ms)
                <input
                  className="input mono tabular"
                  type="number"
                  min={0}
                  max={selectedAudio.out_ms - 100}
                  step={50}
                  style={{ height: 26, fontSize: 12, marginTop: 2 }}
                  value={selectedAudio.in_ms}
                  onChange={(e) => {
                    const v = Math.max(0, Math.min(selectedAudio.out_ms - 100, Number(e.target.value) || 0));
                    setAudioSegs((prev) => prev.map((s) => (s.id === selectedAudio.id ? { ...s, in_ms: v } : s)));
                  }}
                />
              </label>
              <label className="muted" style={{ fontSize: 11 }}>
                Trim Out (ms)
                <input
                  className="input mono tabular"
                  type="number"
                  min={selectedAudio.in_ms + 100}
                  max={selectedAudio.source_duration_ms}
                  step={50}
                  style={{ height: 26, fontSize: 12, marginTop: 2 }}
                  value={selectedAudio.out_ms}
                  onChange={(e) => {
                    const v = Math.max(selectedAudio.in_ms + 100, Math.min(selectedAudio.source_duration_ms, Number(e.target.value) || selectedAudio.source_duration_ms));
                    setAudioSegs((prev) => prev.map((s) => (s.id === selectedAudio.id ? { ...s, out_ms: v } : s)));
                  }}
                />
              </label>
              <label className="muted" style={{ fontSize: 11 }}>
                Volume: {Math.round(selectedAudio.volume * 100)}%
                <input
                  type="range"
                  min={0}
                  max={2}
                  step={0.05}
                  value={selectedAudio.volume}
                  onChange={(e) => {
                    const v = Number(e.target.value);
                    setAudioSegs((prev) => prev.map((s) => (s.id === selectedAudio.id ? { ...s, volume: v } : s)));
                  }}
                  style={{ width: "100%" }}
                />
              </label>
              <audio
                controls
                src={`/api/editing/audio-file?path=${encodeURIComponent(selectedAudio.file_path)}`}
                style={{ width: "100%", height: 28 }}
              />
            </>
          ) : null}
        </div>
      </div>

      <div className="muted" style={{ fontSize: 11 }}>
        Tip: Click/drag the top ruler to scrub to any millisecond • Drag bar edges to trim • Drag audio bars horizontally to shift timing • Select + <strong>Split</strong> cuts at the blue playhead.
      </div>
    </div>
  );
}
