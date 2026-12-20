/** Supabase token provider interface. The SDK never stores credentials. */

export interface TokenProvider {
  /** Returns the current bearer credential; refreshes on demand. */
  token(): Promise<string>;
}

export class StaticTokenProvider implements TokenProvider {
  private readonly value: string;

  constructor(value: string) {
    if (!value) {
      throw new Error("token_value_required");
    }
    this.value = value;
  }

  token(): Promise<string> {
    return Promise.resolve(this.value);
  }
}
