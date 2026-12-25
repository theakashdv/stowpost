import Hls from 'hls.js';
import { useEffect, useRef, useState } from 'react';
import { formatBytes, StorageObject } from '../api';

export function MediaPlayerApp({
  initialObjectId,
  objects,
}: {
  initialObjectId?: string | null;
  objects: StorageObject[];
}) {
  const mediaItems = objects.filter(
    (o) =>
      o.mime_type.startsWith('image/') ||
      o.mime_type.startsWith('video/') ||
      o.mime_type.startsWith('audio/')
  );
  const [selectedId, setSelectedId] = useState(initialObjectId || mediaItems[0]?.id || '');
  const [imgWidth, setImgWidth] = useState(640);
  const [imgFormat, setImgFormat] = useState<'webp' | 'avif' | 'png' | 'jpeg'>('webp');
  const [useHls, setUseHls] = useState(false);
  const [hlsLevels, setHlsLevels] = useState<string[]>([]);
  const videoRef = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    if (initialObjectId) setSelectedId(initialObjectId);
  }, [initialObjectId]);

  const active = objects.find((o) => o.id === selectedId) ?? mediaItems[0] ?? null;
  const isVideo = Boolean(active?.mime_type.startsWith('video/'));
  const isAudio = Boolean(active?.mime_type.startsWith('audio/'));
  const isImage = Boolean(active?.mime_type.startsWith('image/'));

  useEffect(() => {
    const vid = videoRef.current;
    if (!vid || !active || !isVideo || !useHls) {
      setHlsLevels([]);
      return;
    }

    const hlsUrl = `/videos/${active.id}/hls/master.m3u8`;
    if (Hls.isSupported()) {
      const hls = new Hls({ enableWorker: true });
      hls.loadSource(hlsUrl);
      hls.attachMedia(vid);
      hls.on(Hls.Events.MANIFEST_PARSED, (_e, data) => {
        setHlsLevels(data.levels.map((lvl, idx) => `${idx}: ${lvl.height || '?'}p`));
      });
      return () => {
        hls.destroy();
      };
    } else if (vid.canPlayType('application/vnd.apple.mpegurl')) {
      vid.src = hlsUrl;
    }
    return undefined;
  }, [active?.id, isVideo, useHls]);

  return (
    <div style={{ display: 'grid', gap: 10 }}>
      <div className="panel" style={{ marginBottom: 0, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <select
          className="select"
          value={active?.id || ''}
          onChange={(e) => setSelectedId(e.target.value)}
          aria-label="Select media object"
        >
          {mediaItems.map((m) => (
            <option key={m.id} value={m.id}>
              {m.object_key} ({m.mime_type} · {formatBytes(m.size_bytes)})
            </option>
          ))}
        </select>

        {isImage && (
          <>
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 11 }}>
              Width:
              <input
                type="number"
                className="input"
                style={{ width: 80 }}
                min={64}
                max={4096}
                value={imgWidth}
                onChange={(e) => setImgWidth(Number(e.target.value) || 640)}
              />
            </label>
            <select
              className="select"
              value={imgFormat}
              onChange={(e) => setImgFormat(e.target.value as 'webp' | 'avif' | 'png' | 'jpeg')}
              aria-label="Image transform format"
            >
              <option value="webp">webp</option>
              <option value="avif">avif</option>
              <option value="png">png</option>
              <option value="jpeg">jpeg</option>
            </select>
          </>
        )}

        {isVideo && (
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12 }}>
            <input type="checkbox" checked={useHls} onChange={(e) => setUseHls(e.target.checked)} />
            Attach HLS.js playlist
          </label>
        )}
      </div>

      {!active ? (
        <p className="muted">No image, video, or audio objects in workspace yet.</p>
      ) : isImage ? (
        <div className="panel" style={{ marginBottom: 0 }}>
          <div className="mono muted" style={{ fontSize: 11, marginBottom: 8 }}>
            /images/{active.id}?w={imgWidth}&amp;format={imgFormat}
          </div>
          <img
            src={`/images/${active.id}?w=${imgWidth}&format=${imgFormat}`}
            alt={active.object_key}
            style={{ maxWidth: '100%', maxHeight: 420, objectFit: 'contain', border: '1px solid var(--border)' }}
          />
        </div>
      ) : isVideo ? (
        <div className="panel" style={{ marginBottom: 0 }}>
          {hlsLevels.length > 0 && (
            <div className="muted" style={{ fontSize: 11, marginBottom: 6 }}>
              HLS levels: {hlsLevels.join(', ')}
            </div>
          )}
          <video
            ref={videoRef}
            controls
            preload="metadata"
            src={useHls ? undefined : `/videos/${active.id}`}
            poster={`/videos/${active.id}/poster`}
            style={{ width: '100%', maxHeight: 420, background: '#000' }}
          />
        </div>
      ) : isAudio ? (
        <div className="panel" style={{ marginBottom: 0 }}>
          <audio controls src={`/v1/objects/${active.id}/download`} style={{ width: '100%' }} />
        </div>
      ) : null}
    </div>
  );
}
