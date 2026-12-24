import type { AttachedFile } from '@/types';

/** Models look at pictures in less detail than this, so bigger ones only take time. */
const LONGEST_SIDE = 1536;
/** Roughly what a picture takes of the conversation length. Models differ a lot. */
const PICTURE_TOKENS = 1000;

export const isPicture = (file: File) =>
  file.type.startsWith('image/') && file.type !== 'image/svg+xml';

/** Turn any picture the browser can show into a JPEG that every model can read. */
export async function readPicture(file: File): Promise<AttachedFile> {
  let bitmap: ImageBitmap;
  try {
    bitmap = await createImageBitmap(file);
  } catch {
    throw new Error("This picture couldn't be read. Try a PNG or JPEG file.");
  }
  const scale = Math.min(1, LONGEST_SIDE / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  const context = canvas.getContext('2d');
  if (!context) throw new Error("This picture couldn't be read.");
  // JPEG has no transparency, which would turn black.
  context.fillStyle = '#fff';
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  return {
    name: file.name || 'picture',
    picture: canvas.toDataURL('image/jpeg', 0.9),
    tokens: PICTURE_TOKENS,
  };
}
