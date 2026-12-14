/** `list[index]`, failing the test with a clear message when it is missing. */
export function at<T>(list: readonly T[], index: number): T {
  const item = list[index];
  if (item === undefined) {
    throw new Error(`Expected an item at index ${index}; the list has ${list.length}.`);
  }
  return item;
}
