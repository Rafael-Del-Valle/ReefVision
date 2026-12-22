import { deflateSync, crc32 } from "node:zlib";
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { createHash } from "node:crypto";

const width = 192;
function chunk(type: string, data: Buffer) {
  const name = Buffer.from(type);
  const size = Buffer.alloc(4);
  size.writeUInt32BE(data.length);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([name, data])));
  return Buffer.concat([size, name, data, crc]);
}

/** Independent synthetic color fields. Only PNG bytes enter ReefVision; the reviewer draws every mask. */
export async function makeFirstSegmentationImages(dir: string) {
  await mkdir(dir, { recursive: true });
  const frames = [];
  for (let i = 0; i < 17; i++) {
    const x = 22 + ((i * 23) % 82),
      y = 16 + ((i * 17) % 83),
      w = 48 + ((i * 3) % 23),
      h = 41 + ((i * 7) % 28);
    const pixels = Buffer.alloc((width * 3 + 1) * width);
    for (let row = 0; row < width; row++)
      for (let col = 0; col < width; col++) {
        const inner = col >= x && col < x + w && row >= y && row < y + h;
        const n = (row * (i + 1) + col * 3) % 17;
        const off = row * (width * 3 + 1) + 1 + col * 3;
        pixels[off] = inner ? 221 + n : 11 + n;
        pixels[off + 1] = inner ? 64 + n : 32 + n;
        pixels[off + 2] = inner ? 25 + n : 57 + n;
      }
    const header = Buffer.alloc(13);
    header.writeUInt32BE(width, 0);
    header.writeUInt32BE(width, 4);
    header[8] = 8;
    header[9] = 2;
    const png = Buffer.concat([
      Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
      chunk("IHDR", header),
      chunk("IDAT", deflateSync(pixels)),
      chunk("IEND", Buffer.alloc(0)),
    ]);
    const filename =
      (i === 16
        ? "new-observation"
        : "independent-" + String(i + 1).padStart(2, "0")) + ".png";
    const file = path.join(dir, filename);
    await writeFile(file, png);
    frames.push({
      filename,
      file,
      width,
      points: [
        [x, y],
        [x + w, y],
        [x + w, y + h],
        [x, y + h],
      ],
      sha256: createHash("sha256").update(png).digest("hex"),
    });
  }
  return frames;
}
