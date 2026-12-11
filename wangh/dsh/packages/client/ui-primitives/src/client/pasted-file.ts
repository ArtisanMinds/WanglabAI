/** Browser-only origin marker; file contents are read only on a restore gesture. */
const sources = new WeakSet<File>()
/** Create a pasted-text attachment without retaining a second copy of its contents. */
export function pastedTextFile(text: string, name: string): File {
  const file = new File([text], name, { type: 'text/plain' })
  sources.add(file)
  return file
}
/** Whether a draft file was created by long-text paste. */
export function isPastedTextFile(file: File): boolean { return sources.has(file) }
/** Read pasted content on demand; ordinary uploaded files cannot be restored as a paste. */
export async function pastedFileText(file: File): Promise<string | undefined> {
  return sources.has(file) ? file.text() : undefined
}
