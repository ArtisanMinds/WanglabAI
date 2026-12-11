interface Ranked<T> {
  readonly item: T
  readonly index: number
  readonly prefix: boolean
  readonly score: number
}

function boundaryBonus(name: string, index: number): number {
  return index === 0 || name.charAt(index - 1) === '-' || name.charAt(index - 1) === '_' ? 8 : 0
}

function alignmentScore(name: string, query: string): number | undefined {
  if (query.length > name.length) return undefined
  const noMatch = Number.NEGATIVE_INFINITY
  let previous = Array<number>(name.length).fill(noMatch)
  for (let index = 0; index < name.length; index++) {
    if (name.charAt(index) === query.charAt(0)) previous[index] = 1 + boundaryBonus(name, index) - index
  }
  for (let queryIndex = 1; queryIndex < query.length; queryIndex++) {
    const current = Array<number>(name.length).fill(noMatch)
    let left = noMatch
    let leftLeft = noMatch
    let bestGapped = noMatch
    for (const [index, prior] of previous.entries()) {
      if (leftLeft !== noMatch) bestGapped = Math.max(bestGapped, leftLeft + index - 2)
      if (name.charAt(index) === query.charAt(queryIndex)) {
        const bonus = 1 + boundaryBonus(name, index)
        if (left !== noMatch) current[index] = left + bonus + 4
        if (bestGapped !== noMatch) {
          current[index] = Math.max(current[index] ?? noMatch, bestGapped + bonus + 1 - index)
        }
      }
      leftLeft = left
      left = prior
    }
    previous = current
  }
  const best = Math.max(...previous)
  return best === noMatch ? undefined : best
}

/**
 * Rank named menu entries by case-insensitive ordered-subsequence matching.
 * @param items - menu entries in their original tie-breaking order.
 * @param rawQuery - query to match against each name.
 * @returns matching entries by prefix and score, or the original entries for an empty query.
 */
export function rankByName<T extends { readonly name: string; readonly label?: string }>(items: readonly T[], rawQuery: string): readonly T[] {
  const query = rawQuery.toLowerCase()
  if (query === '') return items
  const ranked: Ranked<T>[] = []
  items.forEach((item, index) => {
    const names = [item.name, ...item.label === undefined ? [] : [item.label]].map(name => name.toLowerCase())
    const scores = names.map(name => alignmentScore(name, query)).filter((score): score is number => score !== undefined)
    if (scores.length > 0) ranked.push({ item, index, prefix: names.some(name => name.startsWith(query)), score: Math.max(...scores) })
  })
  ranked.sort((left, right) =>
    Number(right.prefix) - Number(left.prefix) || right.score - left.score || left.index - right.index)
  return ranked.map(match => match.item)
}
