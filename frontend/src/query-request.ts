/** An aborted request can still finish in a transport/cache; ignore its callbacks. */
export function startQueryRequest<T>(
  load: (signal: AbortSignal) => Promise<T>,
  success: (value: T) => void,
  failure: (error: Error) => void,
) {
  const controller = new AbortController();
  let current = true;
  void load(controller.signal).then(value => {
    if (current && !controller.signal.aborted) success(value);
  }).catch(error => {
    if (current && !controller.signal.aborted) failure(error);
  });
  return () => { current = false; controller.abort(); };
}
