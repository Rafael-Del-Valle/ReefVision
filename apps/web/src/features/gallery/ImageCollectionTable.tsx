import type { ProjectImageListItem } from "../../api/client";
import { StatusBadge } from "../../components/ui/StatusBadge";

type Props = {
  images: ProjectImageListItem[];
  selected: string[];
  onToggle: (id: string) => void;
  onPreview: (id: string) => void;
  onAnnotate?: (id: string) => void;
};

export function ImageCollectionTable({
  images,
  selected,
  onToggle,
  onPreview,
  onAnnotate,
}: Props) {
  return (
    <div
      className="media-table-scroll"
      tabIndex={0}
      aria-label="Scrollable image table"
    >
      <table className="media-collection-table" aria-label="Project images">
        <thead>
          <tr>
            <th scope="col">Batch</th>
            <th scope="col">Filename</th>
            <th scope="col">Dimensions</th>
            <th scope="col">Status</th>
            <th scope="col">Annotations</th>
            <th scope="col">Group</th>
            <th scope="col">Edit</th>
          </tr>
        </thead>
        <tbody>
          {images.map((image) => (
            <tr key={image.id} data-selected={selected.includes(image.id)}>
              <td>
                <input
                  type="checkbox"
                  aria-label={`Select ${image.original_filename}`}
                  checked={selected.includes(image.id)}
                  onChange={() => onToggle(image.id)}
                />
              </td>
              <th scope="row">
                <button
                  type="button"
                  className="media-table-filename"
                  onClick={() => onPreview(image.id)}
                  title={`Preview ${image.original_filename}`}
                >
                  {image.original_filename}
                </button>
              </th>
              <td>
                {image.width_px.toLocaleString()} ×{" "}
                {image.height_px.toLocaleString()} px
              </td>
              <td>
                <StatusBadge status={image.annotation_status} />
              </td>
              <td>{image.annotation_count}</td>
              <td>{image.group_key || "Unassigned"}</td>
              <td>
                <button
                  type="button"
                  className="secondary"
                  aria-label={`Annotate ${image.original_filename}`}
                  disabled={!onAnnotate}
                  onClick={() => onAnnotate?.(image.id)}
                >
                  Annotate
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
