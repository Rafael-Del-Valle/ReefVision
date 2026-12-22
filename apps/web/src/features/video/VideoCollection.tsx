import { useState } from "react";
import type { VideoAssetRecord } from "./videoApi";

export function VideoCollection({
  videos,
  selected,
  onSelect,
  disabled,
}: {
  videos: VideoAssetRecord[];
  selected: string;
  onSelect: (id: string) => void;
  disabled: boolean;
}) {
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const filtered = videos.filter((v) =>
    v.original_filename.toLowerCase().includes(search.trim().toLowerCase()),
  );
  const size = 15;
  const pages = Math.max(1, Math.ceil(filtered.length / size));
  const current = Math.min(page, pages);
  return (
    <section className="media-video-collection" aria-label="Video collection">
      <label>
        Search video collection
        <input
          type="search"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setPage(1);
          }}
        />
      </label>
      <p role="status">
        {filtered.length} matching{" "}
        {filtered.length === 1 ? "source" : "sources"}
      </p>
      {filtered.length > 0 && (
        <div
          className="media-video-table-wrap"
          tabIndex={0}
          aria-label="Scrollable video table"
        >
          <table aria-label="Managed media">
            <thead>
              <tr>
                <th scope="col">Source</th>
                <th scope="col">Dimensions</th>
                <th scope="col">Frames</th>
                <th scope="col">Duration</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {filtered.slice((current - 1) * size, current * size).map((v) => (
                <tr key={v.id} data-selected={v.id === selected}>
                  <th scope="row">
                    <button
                      type="button"
                      aria-pressed={v.id === selected}
                      disabled={disabled}
                      onClick={() => onSelect(v.id)}
                    >
                      {v.original_filename}
                    </button>
                  </th>
                  <td>
                    {v.width_px} × {v.height_px} px
                  </td>
                  <td>{v.frame_count}</td>
                  <td>
                    {v.metadata_json?.pose_still_source
                      ? "Still image"
                      : v.duration_seconds.toFixed(1) + " s"}
                  </td>
                  <td>{v.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {pages > 1 && (
        <nav aria-label="Video collection pages">
          <button
            type="button"
            disabled={current === 1}
            onClick={() => setPage(current - 1)}
          >
            Previous page
          </button>
          <span>
            Page {current} of {pages}
          </span>
          <button
            type="button"
            disabled={current === pages}
            onClick={() => setPage(current + 1)}
          >
            Next page
          </button>
        </nav>
      )}
    </section>
  );
}
