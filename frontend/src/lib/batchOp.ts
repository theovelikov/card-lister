/**
 * Run a bulk API operation in batches, calling onProgress after each batch.
 *
 * Returns the merged results from all batches.
 */
export async function batchOp<TItem, TResult>(
  items: TItem[],
  apiFn: (batch: TItem[]) => Promise<TResult>,
  opts: {
    batchSize?: number;
    onProgress: (done: number, total: number) => void;
    onBatchDone?: (result: TResult, batch: TItem[]) => void;
  }
): Promise<TResult[]> {
  const size = opts.batchSize ?? 10;
  const results: TResult[] = [];

  for (let i = 0; i < items.length; i += size) {
    const chunk = items.slice(i, i + size);
    opts.onProgress(Math.min(i + size, items.length), items.length);
    try {
      const result = await apiFn(chunk);
      results.push(result);
      opts.onBatchDone?.(result, chunk);
    } catch {
      // Let the caller handle partial failures via onBatchDone not being called
    }
  }

  return results;
}
