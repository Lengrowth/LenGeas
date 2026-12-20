/** Telemetry hooks injected by the host application. */

export interface TelemetryHooks {
  onRequest(method: string, path: string): void;
  onResponse(method: string, path: string, status: number, elapsedMs: number): void;
  onRetry(attempt: number, delayMs: number, reason: string): void;
  onError(code: string, message: string): void;
}

export class NoTelemetry implements TelemetryHooks {
  onRequest(): void {}
  onResponse(): void {}
  onRetry(): void {}
  onError(): void {}
}

export class InMemoryTelemetry implements TelemetryHooks {
  readonly requestEvents: Array<[string, string]> = [];
  readonly responseEvents: Array<[string, string, number, number]> = [];
  readonly retryEvents: Array<[number, number, string]> = [];
  readonly errorEvents: Array<[string, string]> = [];

  onRequest(method: string, path: string): void {
    this.requestEvents.push([method, path]);
  }

  onResponse(method: string, path: string, status: number, elapsedMs: number): void {
    this.responseEvents.push([method, path, status, elapsedMs]);
  }

  onRetry(attempt: number, delayMs: number, reason: string): void {
    this.retryEvents.push([attempt, delayMs, reason]);
  }

  onError(code: string, message: string): void {
    this.errorEvents.push([code, message]);
  }
}
