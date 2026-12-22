import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { getImages } from "../../api/client";
import { openGalleryPoseStill } from "./poseActiveLearningApi";

export function GalleryPoseStill({
  projectId,
  disabled,
  onOpen,
}: {
  projectId: string;
  disabled: boolean;
  onOpen: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [filename, setFilename] = useState("");
  const [imageId, setImageId] = useState("");
  const [page, setPage] = useState(1);
  const images = useQuery({
    queryKey: ["pose-gallery-stills", projectId, filename, page],
    enabled: open,
    queryFn: ({ signal }) =>
      getImages(projectId, { filename, page, pageSize: 24 }, signal),
  });
  const source = useMutation({
    mutationFn: () => openGalleryPoseStill(projectId, imageId),
    onSuccess: (video) => onOpen(video.id),
  });
  return (
    <details onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Open a gallery still for pose review</summary>
      {open && (
        <>
          <p>
            Open the original image at its source resolution. Create one animal
            track per individual on frame zero. A still has no elapsed time or
            track continuity.
          </p>
          <label>
            Find gallery image
            <input
              value={filename}
              onChange={(e) => {
                setFilename(e.target.value);
                setImageId("");
                setPage(1);
              }}
            />
          </label>
          <label>
            Gallery image
            <select
              value={imageId}
              onChange={(e) => setImageId(e.target.value)}
            >
              <option value="">Select an image</option>
              {images.data?.items.map((i) => (
                <option key={i.id} value={i.id}>
                  {i.original_filename}
                </option>
              ))}
            </select>
          </label>
          {images.data && images.data.pages > 1 && (
            <div>
              <button
                disabled={page === 1}
                onClick={() => {
                  setPage(page - 1);
                  setImageId("");
                }}
              >
                Previous images
              </button>{" "}
              {page} / {images.data.pages}{" "}
              <button
                disabled={page === images.data.pages}
                onClick={() => {
                  setPage(page + 1);
                  setImageId("");
                }}
              >
                Next images
              </button>
            </div>
          )}
          <button
            disabled={disabled || !imageId || source.isPending}
            onClick={() => source.mutate()}
          >
            Open still in pose editor
          </button>
          {(images.error || source.error) && (
            <p role="alert">{(images.error || source.error)?.message}</p>
          )}
        </>
      )}
    </details>
  );
}
