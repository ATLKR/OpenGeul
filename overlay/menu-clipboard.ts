import { captureAsyncClipboardContext } from './input-handler-keyboard';

function tryNativePaste(owner: Document, input: HTMLTextAreaElement): boolean {
  let receivedNativePaste = false;
  // The host image handler stops later listeners on the textarea. Observe the
  // original input during document capture, before that handler takes ownership.
  const observePaste = (event: ClipboardEvent) => {
    if (event.target === input) receivedNativePaste = true;
  };
  owner.addEventListener('paste', observePaste, true);
  try {
    // Chromium may reject this deprecated command or report true without a paste.
    // Observe actual delivery instead of treating the boolean as an edit receipt.
    owner.execCommand('paste');
  } catch {
    // Clipboard.read provides the supported asynchronous path below.
  } finally {
    owner.removeEventListener('paste', observePaste, true);
  }
  return receivedNativePaste;
}

/** Menu paste uses the same rich paste pipeline as the browser's native event. */
export async function performMenuPaste(self: any): Promise<boolean> {
  if (!self.active || self.isFormMode?.()) return false;
  const input: HTMLTextAreaElement = self.textarea;
  const owner = input.ownerDocument;
  if (owner !== document) return false;
  const context = captureAsyncClipboardContext(self);
  const isCurrent = () => self.textarea === input && input.ownerDocument === owner
    && owner.activeElement === input && context.isCurrent();
  try {
    self.focusTextarea();
    if (!isCurrent()) return false;
    if (tryNativePaste(owner, input)) return true;
    if (!isCurrent()) return false;
    const clipboard = navigator.clipboard;
    const data = new DataTransfer();
    let hasPayload = false;
    if (clipboard?.read) {
      try {
        const items = await clipboard.read();
        if (!isCurrent()) return false;
        for (const item of items) {
          for (const type of item.types) {
            if (type !== 'text/plain' && type !== 'text/html' && type !== 'text/rtf'
              && !type.startsWith('image/')) continue;
            const blob = await item.getType(type);
            if (!isCurrent()) return false;
            if (type.startsWith('image/')) {
              data.items.add(new File([blob], 'clipboard-image', { type }));
              hasPayload = true;
            } else {
              const value = await blob.text();
              if (!isCurrent()) return false;
              if (value) { data.setData(type, value); hasPayload = true; }
            }
          }
        }
      } catch (error) {
        if (!isCurrent()) return false;
        // WebViews with only plain clipboard support still get a real OS read.
        if (hasPayload || !clipboard.readText) throw error;
        const text = await clipboard.readText();
        if (!isCurrent()) return false;
        if (text) { data.setData('text/plain', text); hasPayload = true; }
      }
    } else if (clipboard?.readText) {
      const text = await clipboard.readText();
      if (!isCurrent()) return false;
      if (text) { data.setData('text/plain', text); hasPayload = true; }
    } else {
      throw new Error('클립보드를 읽을 수 없습니다. 다시 복사한 뒤 붙여넣어 주세요.');
    }
    if (!isCurrent() || !hasPayload) return false;
    context.dispose();
    self.onPaste(new ClipboardEvent('paste', { clipboardData: data }));
    return true;
  } finally {
    context.dispose();
  }
}
