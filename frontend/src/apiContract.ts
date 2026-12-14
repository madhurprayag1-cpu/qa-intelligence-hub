// Type-level bridge between the hand-written API client (api.ts) and the
// types generated from the backend's OpenAPI contract.
//
// frontend/src/generated/api-types.ts is generated from
// .qa/openapi-baseline.json by `npm run gen:api` and checked in CI by
// `npm run check:api`. Never edit it by hand.
//
// Why this file exists: api.ts declares its request and response types through
// these helpers, so a backend field rename or removal changes the generated
// file, and `tsc -b` (npm run build) then fails wherever the frontend still
// uses the old name.
//
// Many backend routes still answer with an untyped body (OpenAPI `{}` or a
// free-form object). For those, ApiResponseOr<...> falls back to the
// hand-written type from types.ts. Once the backend adds a response_model,
// regenerating the file switches that route to the generated type with no
// change here.
import type { components, paths } from "./generated/api-types";

export type ApiSchemas = components["schemas"];

/** A named schema from the backend contract, e.g. ApiSchema<"BankAccount">. */
export type ApiSchema<Name extends keyof ApiSchemas> = ApiSchemas[Name];

export type ApiPath = keyof paths;
type HttpMethod = "get" | "post" | "put" | "delete" | "patch";

/** Methods the backend actually serves on a path. */
export type ApiMethod<P extends ApiPath> = {
  [M in HttpMethod]: paths[P][M] extends { responses: unknown } ? M : never;
}[HttpMethod];

type Operation<P extends ApiPath, M extends ApiMethod<P>> = paths[P][M];

type JsonContent<R> = R extends { content: { "application/json": infer Body } } ? Body : never;

type SuccessResponse<Responses> = Responses extends { 200: infer Ok }
  ? Ok
  : Responses extends { 201: infer Created }
    ? Created
    : never;

/** JSON body of the 200 (or 201) response of an operation, as generated. */
export type ApiResponse<P extends ApiPath, M extends ApiMethod<P>> =
  Operation<P, M> extends { responses: infer Responses } ? JsonContent<SuccessResponse<Responses>> : never;

/** JSON request body of an operation, as generated. */
export type ApiRequestBody<P extends ApiPath, M extends ApiMethod<P>> =
  Operation<P, M> extends { requestBody?: infer Body } ? JsonContent<NonNullable<Body>> : never;

/**
 * openapi-typescript marks fields that have a server-side default as required
 * (right for responses, which always carry them). For a request body the
 * client may leave those out; list them here. The keys are checked, so a
 * renamed field is a build error.
 */
export type WithDefaults<Body, Keys extends keyof Body> = Omit<Body, Keys> & Partial<Pick<Body, Keys>>;

/**
 * True when the contract does not describe the shape: `{}` (generated as
 * `unknown`), a free-form object (`{ [key: string]: unknown }`) or an array of
 * either.
 */
export type IsUntyped<T> = unknown extends T
  ? true
  : T extends readonly (infer Item)[]
    ? IsUntyped<Item>
    : string extends keyof T
      ? unknown extends T[string]
        ? true
        : false
      : false;

/**
 * The generated response type when the backend declares one; otherwise the
 * hand-written fallback. Regenerating after a backend response_model lands
 * switches the route over automatically.
 */
export type ApiResponseOr<P extends ApiPath, M extends ApiMethod<P>, Fallback> =
  IsUntyped<ApiResponse<P, M>> extends true ? Fallback : ApiResponse<P, M>;

/** Same as ApiResponseOr, for request bodies. */
export type ApiRequestBodyOr<P extends ApiPath, M extends ApiMethod<P>, Fallback> =
  IsUntyped<ApiRequestBody<P, M>> extends true ? Fallback : ApiRequestBody<P, M>;

// ---------------------------------------------------------------------------
// Contract checks for hand-written types that views still use
// ---------------------------------------------------------------------------
//
// Some views (outside api.ts) keep state in the hand-written types from
// types.ts, and those types are looser or stricter than the contract in ways
// that are harmless (string vs enum, optional vs defaulted, null vs undefined).
// For those routes api.ts keeps the hand-written type at its boundary and
// lists a ContractCheck below it. The check fails the build when the
// hand-written type uses a field the backend no longer has (a rename or a
// removal) or a field whose type cannot match (e.g. number vs string).

type KnownKeys<T> = keyof {
  [K in keyof T as string extends K ? never : number extends K ? never : K]: T[K];
};

type IsPlainObject<T> = [T] extends [readonly unknown[]]
  ? false
  : [T] extends [(...args: never[]) => unknown]
    ? false
    : [T] extends [object]
      ? true
      : false;

type ValueMismatch<Hand, Gen, Path extends string> = unknown extends Gen
  ? never
  : [Hand] extends [readonly (infer HandItem)[]]
    ? [Gen] extends [readonly (infer GenItem)[]]
      ? ValueMismatch<NonNullable<HandItem>, NonNullable<GenItem>, `${Path}[]`>
      : `${Path}: list in the UI, not a list in the contract`
    : IsPlainObject<Hand> extends true
      ? IsPlainObject<Gen> extends true
        ? ObjectMismatch<Hand, Gen, never, `${Path}.`>
        : `${Path}: object in the UI, not an object in the contract`
      : [Hand & Gen] extends [never]
        ? `${Path}: type does not match the contract`
        : never;

type ObjectMismatch<Hand, Gen, Extra extends PropertyKey, Prefix extends string> =
  | {
      [K in Exclude<KnownKeys<Hand>, keyof Gen | Extra>]: `${Prefix}${K & string}: not in the backend contract`;
    }[Exclude<KnownKeys<Hand>, keyof Gen | Extra>]
  | {
      [K in Exclude<KnownKeys<Hand> & keyof Gen, Extra>]: ValueMismatch<
        NonNullable<Hand[K]>,
        NonNullable<Gen[K]>,
        `${Prefix}${K & string}`
      >;
    }[Exclude<KnownKeys<Hand> & keyof Gen, Extra>];

/**
 * Every problem found when comparing a hand-written type with the generated
 * contract, as readable strings; `never` when they agree. `Extra` lists
 * top-level fields the UI knowingly has that the contract does not (each must
 * be explained where it is used).
 */
export type ContractMismatch<Hand, Gen, Extra extends PropertyKey = never> = ObjectMismatch<
  Hand,
  Gen,
  Extra,
  ""
>;

/**
 * Compiles only when the mismatch list is empty:
 *   AssertContract<ContractMismatch<Booking, ApiSchema<"BookingResponse">>>
 * Otherwise `tsc -b` fails and prints the mismatching fields, e.g.
 * `"balance: not in the backend contract"`.
 */
export type AssertContract<Mismatch extends never> = Mismatch;
