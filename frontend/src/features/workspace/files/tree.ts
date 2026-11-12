/** Left padding of a row `depth` folders deep; files line up with their folder's name. */
export function indent(depth: number): number {
  return 4 + depth * 20
}

export function joinPath(folder: string, name: string): string {
  return folder ? `${folder}/${name}` : name
}
