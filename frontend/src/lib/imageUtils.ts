export const isHeicFile = (f: File): boolean =>
  /\.(heic|heif)$/i.test(f.name) || f.type === "image/heic" || f.type === "image/heif";

/**
 * Convert a HEIC/HEIF file to JPEG via the backend. Returns the original file if not HEIC.
 */
export async function convertHeicToJpeg(file: File): Promise<File> {
  if (!isHeicFile(file)) return file;
  const form = new FormData();
  form.append("file", file);
  const res = await fetch("/api/identify/convert?enhance=false", { method: "POST", body: form });
  if (!res.ok) throw new Error("Failed to convert HEIC image");
  const blob = await res.blob();
  const name = file.name.replace(/\.(heic|heif)$/i, ".jpg");
  return new File([blob], name, { type: "image/jpeg" });
}

export async function enhanceScan(file: File): Promise<File> {
  try {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch("/api/identify/convert?enhance=true", { method: "POST", body: form });
    if (!res.ok) return file;
    const blob = await res.blob();
    return new File([blob], file.name, { type: "image/jpeg" });
  } catch {
    return file;
  }
}

/**
 * Rotate an image 90° clockwise via an offscreen canvas.
 * Returns a new JPEG File and a blob URL for immediate display.
 */
export function rotateImage(src: string): Promise<{ file: File; url: string }> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      const canvas = document.createElement("canvas");
      canvas.width = img.height;
      canvas.height = img.width;
      const ctx = canvas.getContext("2d");
      if (!ctx) return reject(new Error("Canvas not supported"));
      ctx.translate(canvas.width / 2, canvas.height / 2);
      ctx.rotate(Math.PI / 2);
      ctx.drawImage(img, -img.width / 2, -img.height / 2);
      canvas.toBlob(
        (blob) => {
          if (!blob) return reject(new Error("Failed to create rotated image"));
          const file = new File([blob], "rotated.jpg", { type: "image/jpeg" });
          const url = URL.createObjectURL(blob);
          resolve({ file, url });
        },
        "image/jpeg",
        0.95
      );
    };
    img.onerror = () => reject(new Error("Failed to load image for rotation"));
    img.src = src;
  });
}

const MAX_DIMENSION = 1600;
const JPEG_QUALITY = 0.85;

/**
 * Downscale an image file so its longest side is at most `maxDimension` pixels
 * and re-encode as JPEG. Returns the original file unchanged if it's already
 * small enough or if resizing fails.
 */
export function resizeImageForUpload(file: File, maxDimension = MAX_DIMENSION, quality = JPEG_QUALITY): Promise<File> {
  return new Promise((resolve) => {
    const img = new Image();
    const objectUrl = URL.createObjectURL(file);

    img.onload = () => {
      URL.revokeObjectURL(objectUrl);
      const { width, height } = img;

      if (width <= maxDimension && height <= maxDimension) {
        resolve(file);
        return;
      }

      const scale = maxDimension / Math.max(width, height);
      const newWidth = Math.round(width * scale);
      const newHeight = Math.round(height * scale);

      const canvas = document.createElement("canvas");
      canvas.width = newWidth;
      canvas.height = newHeight;
      const ctx = canvas.getContext("2d");
      if (!ctx) {
        resolve(file);
        return;
      }

      ctx.drawImage(img, 0, 0, newWidth, newHeight);

      canvas.toBlob(
        (blob) => {
          if (!blob) {
            resolve(file);
            return;
          }
          resolve(new File([blob], file.name, { type: "image/jpeg" }));
        },
        "image/jpeg",
        quality
      );
    };

    img.onerror = () => {
      URL.revokeObjectURL(objectUrl);
      resolve(file);
    };

    img.src = objectUrl;
  });
}
