import { Locator, Page } from "@playwright/test";

/**
 * Custom error hierarchy for Self-Healing locator execution.
 */
export class SelfHealingError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "SelfHealingError";
  }
}

export class AmbiguousMatchError extends SelfHealingError {
  readonly selector: string;
  readonly matchCount: number;

  constructor(selector: string, matchCount: number) {
    super(`Self-healing rejected '${selector}': ${matchCount} elements in the DOM carry its name. Nothing was done.`);
    this.name = "AmbiguousMatchError";
    this.selector = selector;
    this.matchCount = matchCount;
  }
}

export class HealingFailedError extends SelfHealingError {
  readonly originalSelector: string;

  constructor(originalSelector: string, reason: string = "no resilient semantic locator could be synthesized") {
    super(`Self-healing failed for selector '${originalSelector}': ${reason}.`);
    this.name = "HealingFailedError";
    this.originalSelector = originalSelector;
  }
}

/** Elements exist, but none can be said to be the wanted one. A person has to look at the selector. */
export class HealingNeedsReviewError extends HealingFailedError {
  constructor(originalSelector: string, reason: string) {
    super(originalSelector, `needs review: ${reason}`);
    this.name = "HealingNeedsReviewError";
  }
}

export interface HealingCandidate {
  selector: string;
  strategy: "TEST_ID" | "ACCESSIBLE_ROLE" | "PLACEHOLDER" | "TEXT" | "ID";
  confidence: number;
  justification: string;
  /** Position of the element among all elements of the document when the candidates were read. */
  elementIndex: number;
}

export interface HealingResult {
  healed: boolean;
  status: "ORIGINAL_RESOLVED" | "VERIFIED" | "NEEDS_REVIEW" | "AMBIGUOUS_MATCH" | "HEALING_FAILED";
  originalSelector: string;
  healedSelector?: string;
  matchCount: number;
  strategy?: string;
  confidence: number;
  verified: boolean;
  durationMs: number;
  diagnosis?: string;
  justification?: string;
  candidates?: string[];
}

export interface HealingOptions {
  timeoutMs?: number;
  /**
   * The name of the wanted element. It replaces the names in the selector; a selector with
   * only a position, a tag or a class gives none, so it cannot be healed without this.
   * It is compared with the test id, id, label, placeholder and visible text of each element.
   */
  wantedName?: string;
  throwOnAmbiguous?: boolean;
  throwOnFailure?: boolean;
  apiUrl?: string;
}

/** An element of the page with every name it carries. */
interface NamedElement {
  index: number;
  names: string[];
  kind: "clickable" | "field" | "other";
}

// They tell the kind of element, not which one: "search-flights-btn" and "Search Flights" are one name.
const WIDGET_WORDS = new Set(["btn", "button", "link", "input", "field", "textbox"]);

/** A name as comparable words: "search-flights-btn", "searchFlights" and "🔍 Search Flights" are all "search flights". */
function comparable(name: string): string {
  const words = name
    .replace(/(\p{Ll}|\p{N})(\p{Lu})/gu, "$1 $2")
    .toLowerCase()
    .match(/[\p{L}\p{N}]+/gu);
  return (words ?? []).filter((word) => !WIDGET_WORDS.has(word)).join(" ");
}

/** The last step of a CSS or XPath selector: the element itself, without its ancestors. Empty for a list of selectors. */
function lastStep(selector: string, isXPath: boolean): string {
  let step = "";
  let quote = "";
  let depth = 0;
  for (const char of selector) {
    if (quote) {
      if (char === quote) quote = "";
    } else if (char === "'" || char === '"') {
      quote = char;
    } else if (char === "[" || char === "(") {
      depth += 1;
    } else if (char === "]" || char === ")") {
      depth -= 1;
    } else if (depth === 0 && char === (isXPath ? "|" : ",")) {
      return "";
    } else if (depth === 0 && (isXPath ? char === "/" : /[\s>+~]/.test(char))) {
      step = "";
      continue;
    }
    step += char;
  }
  return step.trim();
}

const NAME_ATTRIBUTES = ["data-testid", "id", "name", "aria-label", "placeholder", "title", "value"];
const QUOTED = String.raw`(?:"([^"]*)"|'([^']*)')`;
// The only parts of a selector that are read. Each one is positive and exact.
const TAG = /^(?:[a-z][\w-]*|\*)/i;
const CSS_CLASS = /^\.[\w-]+/;
const CSS_ID = /^#([\w-]+)/;
const CSS_ATTRIBUTE = new RegExp(String.raw`^\[\s*([\w-]+)\s*=\s*${QUOTED}\s*\]`);
const CSS_TEXT = new RegExp(String.raw`^:text-is\(\s*${QUOTED}\s*\)`);
const XPATH_TEST = new RegExp(
  String.raw`^(?:\[|and\b)\s*(?:@([\w-]+)|text\(\)|\.|normalize-space\((?:\.|text\(\))?\))\s*=\s*${QUOTED}\s*(?:\]|(?=and\b))`
);

/**
 * The names a CSS or XPath selector gives for its own element. Classes are style, not a name.
 *
 * The step is read from start to end. When one part is not in the list above (a negation, a
 * partial match, a position, a choice), the selector gives no name: that part may exclude the
 * element that carries the name.
 */
function namesInStep(selector: string): string[] {
  const source = selector.trim().replace(/^(?:css|xpath)=/, "");
  const isXPath = /^(?:\(|\.?\/)/.test(source);
  if (source.includes("\\")) return [];
  const step = lastStep(source, isXPath);
  const names: string[] = [];
  let rest = step.replace(TAG, "");
  while (rest) {
    const attribute = rest.match(isXPath ? XPATH_TEST : CSS_ATTRIBUTE);
    const text = isXPath ? null : rest.match(CSS_TEXT);
    const id = isXPath ? null : rest.match(CSS_ID);
    const part = attribute ?? text ?? id ?? (isXPath ? null : rest.match(CSS_CLASS));
    if (!part) return [];
    // An XPath test without an attribute compares the text of the element
    if (attribute && (attribute[1] === undefined || NAME_ATTRIBUTES.includes(attribute[1]))) {
      names.push(attribute[2] ?? attribute[3]);
    }
    if (text) names.push(text[1] ?? text[2]);
    if (id) names.push(id[1]);
    rest = rest.slice(part[0].length);
  }
  return names;
}

// One Playwright call with one quoted value; only getByRole takes options, and only a name.
const LOCATOR_CALL = new RegExp(
  String.raw`(getByTestId|getByPlaceholder|getByText|getByLabel|getByRole|locator)\(\s*(?:"([^"\\]*)"|'([^'\\]*)')` +
    String.raw`(?:\s*,\s*\{\s*name:\s*(?:"([^"\\]*)"|'([^'\\]*)')\s*(?:,\s*exact:\s*(?:true|false)\s*)?\})?\s*\)`
);
const LOCATOR_CHAIN = new RegExp(String.raw`^(?:page\.)?(?:${LOCATOR_CALL.source}\.)*${LOCATOR_CALL.source}$`);

/** Every name the broken selector gives for the wanted element; none for position, tag or class only. */
export function namesInSelector(selector: string): string[] {
  const code = selector.trim();
  if (!LOCATOR_CHAIN.test(code)) return namesInStep(code);
  const call = [...code.matchAll(new RegExp(LOCATOR_CALL, "g"))].at(-1)!;
  const value = call[2] ?? call[3];
  const name = call[4] ?? call[5];
  if (call[1] === "getByRole") return name ? [name] : [];
  if (name !== undefined) return [];
  return call[1] === "locator" ? namesInStep(value) : [value];
}

/**
 * Playwright locator helper for a broken selector (AGENTS.md Section 6 & 16).
 *
 * It acts on another locator only when exactly one element carries the name of the wanted
 * element and that locator matches this element alone. The name comes from the selector
 * itself or from the caller (`wantedName`). In every other case it does nothing: no name or
 * no element with that name is NEEDS_REVIEW, several elements are AMBIGUOUS_MATCH.
 */
export class SelfHealingEngine {
  private readonly defaultTimeoutMs: number;

  constructor(defaultTimeoutMs: number = 2000) {
    this.defaultTimeoutMs = defaultTimeoutMs;
  }

  /**
   * Resolves a Playwright locator string (e.g. "page.getByTestId('xyz')" or CSS/XPath)
   * into an executable Playwright Locator on the current page. A call counts only when it is
   * the whole string: inside a longer expression it may be a filter for another element.
   */
  resolveLocator(page: Page, selector: string): Locator {
    // 1. page.getByTestId('id')
    const tidMatch = selector.match(/^(?:page\.)?getByTestId\(['"]([^'"]+)['"]\)$/);
    if (tidMatch) {
      return page.getByTestId(tidMatch[1]);
    }

    // 2. page.getByRole('button' | 'link' | 'textbox', { name: '...' })
    const roleMatch = selector.match(/^(?:page\.)?getByRole\(['"](\w+)['"],\s*\{\s*name:\s*['"]([^'"]+)['"]\s*\}\)$/);
    if (roleMatch) {
      const role = roleMatch[1] as any;
      const name = roleMatch[2];
      return page.getByRole(role, { name, exact: false });
    }

    // 3. page.getByPlaceholder('...')
    const phMatch = selector.match(/^(?:page\.)?getByPlaceholder\(['"]([^'"]+)['"]\)$/);
    if (phMatch) {
      return page.getByPlaceholder(phMatch[1]);
    }

    // 4. page.getByText('...')
    const txtMatch = selector.match(/^(?:page\.)?getByText\(['"]([^'"]+)['"]\)$/);
    if (txtMatch) {
      return page.getByText(txtMatch[1]);
    }

    // 5. page.locator('#id') or raw selector
    const locMatch = selector.match(/^(?:page\.)?locator\(['"]([^'"]+)['"]\)$/);
    if (locMatch) {
      return page.locator(locMatch[1]);
    }

    return page.locator(selector);
  }

  /**
   * Diagnoses why a selector broke based on its syntax.
   */
  diagnoseFailure(selector: string): string {
    if (selector.startsWith("//") || selector.includes("/div") || selector.includes("/form")) {
      return "Hierarchical XPath broken: layout mutations or wrapper elements invalidated the path.";
    }
    if (selector.startsWith(".") || selector.includes(".btn-")) {
      return "Brittle CSS class broken: styles or class hashes modified during build or refactoring.";
    }
    if (selector.startsWith("#")) {
      return "Brittle ID locator failed: element ID was dynamically generated or removed.";
    }
    return "Locator failed due to timing, DOM mutation, or strict mode non-uniqueness.";
  }

  /**
   * Extracts semantic recovery candidates from the live page DOM.
   * Ranks candidates: TestId (0.98) > Accessible Role (0.95) > Placeholder (0.92) > ID (0.85) > Text (0.80).
   */
  async extractCandidates(page: Page, brokenSelector: string): Promise<HealingCandidate[]> {
    const rawCandidates: HealingCandidate[] = [];

    // Evaluate in-page DOM to retrieve candidates
    const extracted = await page.evaluate(() => {
      const items: Array<{ type: string; value: string; index: number }> = [];
      const all = Array.from(document.querySelectorAll("*"));

      // A. data-testid attributes
      const testIdElements = document.querySelectorAll("[data-testid]");
      testIdElements.forEach((el) => {
        const tid = el.getAttribute("data-testid");
        if (tid) {
          items.push({ type: "TEST_ID", value: tid, index: all.indexOf(el) });
        }
      });

      // B. Accessible buttons
      const buttons = document.querySelectorAll("button, input[type='button'], input[type='submit'], [role='button']");
      buttons.forEach((b) => {
        const text = (b.textContent || (b as HTMLInputElement).value || b.getAttribute("aria-label") || "").trim();
        if (text && text.length < 50) {
          items.push({ type: "BUTTON", value: text, index: all.indexOf(b) });
        }
      });

      // C. Accessible inputs with placeholders
      const inputs = document.querySelectorAll("input[placeholder], textarea[placeholder]");
      inputs.forEach((inp) => {
        const ph = inp.getAttribute("placeholder");
        if (ph && ph.trim()) {
          items.push({ type: "PLACEHOLDER", value: ph.trim(), index: all.indexOf(inp) });
        }
      });

      // D. Accessible links
      const links = document.querySelectorAll("a[href], [role='link']");
      links.forEach((a) => {
        const text = (a.textContent || a.getAttribute("aria-label") || "").trim();
        if (text && text.length < 50) {
          items.push({ type: "LINK", value: text, index: all.indexOf(a) });
        }
      });

      // E. Explicit IDs (excluding framework containers)
      const ids = document.querySelectorAll("[id]");
      ids.forEach((el) => {
        const id = el.getAttribute("id");
        if (id && !id.startsWith("root") && !id.startsWith("app") && !id.startsWith("__")) {
          items.push({ type: "ID", value: id, index: all.indexOf(el) });
        }
      });

      return items;
    });

    for (const item of extracted) {
      if (item.type === "TEST_ID") {
        rawCandidates.push({
          selector: `page.getByTestId('${item.value}')`,
          strategy: "TEST_ID",
          confidence: 0.98,
          justification: `Explicit automated test contract data-testid="${item.value}". Decoupled from styling.`,
          elementIndex: item.index,
        });
      } else if (item.type === "BUTTON") {
        rawCandidates.push({
          selector: `page.getByRole('button', { name: '${item.value}' })`,
          strategy: "ACCESSIBLE_ROLE",
          confidence: 0.95,
          justification: `W3C ARIA accessible role 'button' with name '${item.value}'.`,
          elementIndex: item.index,
        });
      } else if (item.type === "PLACEHOLDER") {
        rawCandidates.push({
          selector: `page.getByPlaceholder('${item.value}')`,
          strategy: "PLACEHOLDER",
          confidence: 0.92,
          justification: `User-facing placeholder '${item.value}'. Stable across DOM restyling.`,
          elementIndex: item.index,
        });
      } else if (item.type === "LINK") {
        rawCandidates.push({
          selector: `page.getByRole('link', { name: '${item.value}' })`,
          strategy: "ACCESSIBLE_ROLE",
          confidence: 0.90,
          justification: `W3C ARIA accessible role 'link' with name '${item.value}'.`,
          elementIndex: item.index,
        });
      } else if (item.type === "ID") {
        rawCandidates.push({
          selector: `page.locator('#${item.value}')`,
          strategy: "ID",
          confidence: 0.85,
          justification: `Element identifier id="${item.value}".`,
          elementIndex: item.index,
        });
      }
    }

    // Deduplicate preserving highest confidence
    const map = new Map<string, HealingCandidate>();
    for (const c of rawCandidates) {
      const existing = map.get(c.selector);
      if (!existing || c.confidence > existing.confidence) {
        map.set(c.selector, c);
      }
    }

    return Array.from(map.values()).sort((a, b) => b.confidence - a.confidence);
  }

  /** Every element of the page that has a name, with its kind: what can be clicked, and what can be filled. */
  private async readNamedElements(page: Page): Promise<NamedElement[]> {
    return await page.evaluate(() => {
      const clickableRoles = ["button", "link", "tab", "menuitem", "option", "checkbox", "radio", "switch"];
      const clickableInputs = ["button", "submit", "reset", "image", "checkbox", "radio"];
      const buttonInputs = ["button", "submit", "reset"];
      const found: Array<{ index: number; names: string[]; kind: "clickable" | "field" | "other" }> = [];
      Array.from(document.querySelectorAll("*")).forEach((el, index) => {
        const tag = el.tagName.toLowerCase();
        const role = el.getAttribute("role") ?? "";
        const type = tag === "input" ? (el as HTMLInputElement).type : "";
        let kind: "clickable" | "field" | "other" = "other";
        if (["button", "a", "summary"].includes(tag) || clickableRoles.includes(role) || clickableInputs.includes(type)) {
          kind = "clickable";
        } else if (["input", "textarea", "select"].includes(tag) || role === "textbox") {
          kind = "field";
        }
        const names = ["data-testid", "id", "name", "aria-label", "title", "placeholder", "alt"].map(
          (attribute) => el.getAttribute(attribute) ?? ""
        );
        Array.from((el as HTMLInputElement).labels ?? []).forEach((label) => names.push(label.textContent ?? ""));
        if (buttonInputs.includes(type)) names.push((el as HTMLInputElement).value);
        else if (kind === "clickable") names.push(el.textContent ?? "");
        const given = names.map((name) => name.trim()).filter((name) => name && name.length < 200);
        if (given.length > 0) found.push({ index, names: given, kind });
      });
      return found;
    });
  }

  /**
   * Tries the original selector, and on failure the one element that carries the wanted name.
   *
   * 1. `wantedName`, or else the name in the selector, says which element is wanted.
   * 2. Exactly one element of the right kind (clickable for a click, a field for a fill) must carry them.
   * 3. The new locator must match that element and no other.
   * If one of these fails, nothing is clicked or filled.
   */
  async executeWithHealing(
    page: Page,
    brokenSelector: string,
    actionName: "click" | "fill",
    actionFn: (loc: Locator) => Promise<void>,
    options?: HealingOptions
  ): Promise<HealingResult> {
    const startTime = Date.now();
    const timeout = options?.timeoutMs ?? this.defaultTimeoutMs;
    const throwOnAmbiguous = options?.throwOnAmbiguous ?? true;
    const throwOnFailure = options?.throwOnFailure ?? true;

    // Step 1: Try original selector first with fast timeout
    try {
      const origLocator = this.resolveLocator(page, brokenSelector);
      await origLocator.waitFor({ state: "attached", timeout });
      const origCount = await origLocator.count();
      if (origCount === 1) {
        await actionFn(origLocator);
        return {
          healed: false,
          status: "ORIGINAL_RESOLVED",
          originalSelector: brokenSelector,
          matchCount: 1,
          confidence: 1.0,
          verified: true,
          durationMs: Date.now() - startTime,
        };
      }
    } catch {
      // Original selector failed — self-healing activates
    }

    // Step 2: Extract candidate locators from the accessibility tree / DOM
    const diagnosis = this.diagnoseFailure(brokenSelector);
    const candidates = await this.extractCandidates(page, brokenSelector);

    // Step 3: The elements that carry the wanted name (all of them, when the selector gives several)
    const givenNames = options?.wantedName === undefined ? namesInSelector(brokenSelector) : [options.wantedName];
    const wanted = givenNames.filter((name) => comparable(name));
    const wantedText = wanted.map((name) => `"${name}"`).join(" and ");
    const kind = actionName === "fill" ? "field" : "clickable";
    const named =
      wanted.length === 0
        ? []
        : (await this.readNamedElements(page)).filter((element) => {
            const names = element.names.map(comparable);
            return element.kind === kind && wanted.every((name) => names.includes(comparable(name)));
          });

    // Step 4: Act only on a locator that matches this one element and no other
    if (named.length === 1) {
      for (const candidate of candidates.filter((c) => c.elementIndex === named[0].index)) {
        const target = this.resolveLocator(page, candidate.selector);
        if (!(await this.matchesOnly(target, named[0].index))) continue;
        await actionFn(target);

        return {
          healed: true,
          status: "VERIFIED",
          originalSelector: brokenSelector,
          healedSelector: candidate.selector,
          matchCount: 1,
          strategy: candidate.strategy,
          confidence: candidate.confidence,
          verified: true,
          durationMs: Date.now() - startTime,
          diagnosis,
          justification: `${candidate.justification} [Verified: the only ${kind} element named ${wantedText}].`,
          candidates: candidates.map((c) => c.selector),
        };
      }
    }

    if (named.length > 1) {
      if (throwOnAmbiguous) {
        throw new AmbiguousMatchError(brokenSelector, named.length);
      }
      return {
        healed: false,
        status: "AMBIGUOUS_MATCH",
        originalSelector: brokenSelector,
        matchCount: named.length,
        confidence: 0.0,
        verified: false,
        durationMs: Date.now() - startTime,
        diagnosis,
        justification: `Ambiguous match rejected: ${named.length} ${kind} elements are named ${wantedText}. Nothing was done.`,
        candidates: candidates.map((c) => c.selector),
      };
    }

    if (candidates.length > 0) {
      const reason =
        wanted.length === 0
          ? "the selector gives no element name, only position, tag or style"
          : named.length === 0
            ? `no ${kind} element is named ${wantedText}`
            : `no locator matches only the element named ${wantedText}`;
      if (throwOnFailure) {
        throw new HealingNeedsReviewError(brokenSelector, reason);
      }
      return {
        healed: false,
        status: "NEEDS_REVIEW",
        originalSelector: brokenSelector,
        matchCount: named.length,
        confidence: 0.0,
        verified: false,
        durationMs: Date.now() - startTime,
        diagnosis,
        justification: `Needs review: ${reason}. Nothing was done.`,
        candidates: candidates.map((c) => c.selector),
      };
    }

    if (throwOnFailure) {
      throw new HealingFailedError(brokenSelector, "no resilient semantic locator could be synthesized");
    }

    return {
      healed: false,
      status: "HEALING_FAILED",
      originalSelector: brokenSelector,
      matchCount: 0,
      confidence: 0.0,
      verified: false,
      durationMs: Date.now() - startTime,
      diagnosis,
      justification: "Healing failed: no resilient semantic locator found in DOM.",
      candidates: candidates.map((c) => c.selector),
    };
  }

  /** True when the locator matches one element, and it is the element at this position of the document. */
  private async matchesOnly(locator: Locator, index: number): Promise<boolean> {
    try {
      if ((await locator.count()) !== 1) return false;
      return await locator.evaluate(
        (el, position) => document.querySelectorAll("*")[position] === el,
        index,
        { timeout: this.defaultTimeoutMs }
      );
    } catch {
      return false; // a selector Playwright cannot read, or the page changed meanwhile
    }
  }

  /**
   * Resilient self-healing click.
   */
  async safeClick(page: Page, selector: string, options?: HealingOptions): Promise<HealingResult> {
    return await this.executeWithHealing(
      page,
      selector,
      "click",
      async (loc) => {
        await loc.click({ timeout: options?.timeoutMs ?? this.defaultTimeoutMs });
      },
      options
    );
  }

  /**
   * Resilient self-healing fill.
   */
  async safeFill(page: Page, selector: string, value: string, options?: HealingOptions): Promise<HealingResult> {
    return await this.executeWithHealing(
      page,
      selector,
      "fill",
      async (loc) => {
        await loc.fill(value, { timeout: options?.timeoutMs ?? this.defaultTimeoutMs });
      },
      options
    );
  }
}
