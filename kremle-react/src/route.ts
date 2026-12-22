// Only accept root-relative routes from server responses.
export function localRoute(value: unknown) {
  return typeof value === 'string' && value.startsWith('/') &&
    !value.startsWith('//') && !/[\\\x00-\x1f\x7f]/.test(value) ? value : undefined
}
