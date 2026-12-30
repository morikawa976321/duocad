/** 画面に出す文書の名前。拡張子は出さない。サーバへ送る・一覧と照合する名前は、いつも拡張子つきのファイル名。 */
export function documentTitle(fileName: string): string {
  return fileName.replace(/\.json$/i, '')
}
