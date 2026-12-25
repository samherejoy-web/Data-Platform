const CODES: Record<number, string> = {
  400: 'bad_request',
  401: 'unauthorized',
  403: 'forbidden',
  404: 'not_found',
  405: 'method_not_allowed',
  409: 'conflict',
  413: 'too_large',
  422: 'validation_error',
  429: 'too_many_requests',
  503: 'busy',
};

// The browser can see each part of this error.
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly code = CODES[status] ?? 'internal_error',
    readonly fields: Record<string, string> = {}
  ) {
    super(message);
  }
}
