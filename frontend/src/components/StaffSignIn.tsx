import React, { useEffect, useRef, useState } from "react";
import { DEMO_QA_ENGINEER_EMAIL, errorMessage, login } from "../api";
import type { DemoUser } from "../api";

interface StaffSignInProps {
  /** Why the action was refused, in plain words. */
  message: string;
  /** Called after a successful sign-in; the caller retries the refused action. */
  onSignedIn: (user: DemoUser) => void | Promise<void>;
  onCancel: () => void;
  /** Prefix of every data-testid, so two views can each show one. */
  testIdPrefix: string;
}

/**
 * Inline notice and sign-in form shown when a staff-only action (roadmap P1-6)
 * answers 401/403 for the passenger demo session. It signs in with the
 * existing /auth/login flow; no password is stored in frontend code.
 */
export function StaffSignIn({ message, onSignedIn, onCancel, testIdPrefix }: StaffSignInProps) {
  const [email, setEmail] = useState(DEMO_QA_ENGINEER_EMAIL);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [signInError, setSignInError] = useState<string | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);

  // Bring the prompt into view: the refused button may be far down the page.
  useEffect(() => {
    rootRef.current?.scrollIntoView?.({ block: "nearest" });
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setSignInError(null);
    try {
      const user = await login(email.trim(), password);
      setPassword("");
      await onSignedIn(user);
    } catch (err: unknown) {
      setSignInError(errorMessage(err, "Sign-in failed"));
    } finally {
      setBusy(false);
    }
  };

  const id = (suffix: string) => `${testIdPrefix}-${suffix}`;

  return (
    <div className="alert alert-info fade-in" role="alert" data-testid={testIdPrefix} ref={rootRef}>
      <div style={{ width: "100%" }}>
        <p style={{ margin: 0 }} data-testid={id("message")}>
          🔒 {message}
        </p>
        <form
          onSubmit={(e) => void handleSubmit(e)}
          aria-label="Sign in as QA engineer"
          data-testid={id("form")}
          style={{ display: "flex", flexWrap: "wrap", gap: "8px", alignItems: "flex-end", marginTop: "8px" }}
        >
          <div className="form-group" style={{ margin: 0 }}>
            <label htmlFor={id("email")}>Email</label>
            <input
              id={id("email")}
              type="email"
              autoComplete="username"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
              data-testid={id("email")}
            />
          </div>
          <div className="form-group" style={{ margin: 0 }}>
            <label htmlFor={id("password")}>Password</label>
            <input
              id={id("password")}
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              data-testid={id("password")}
            />
          </div>
          <button type="submit" className="btn btn-primary btn-sm" disabled={busy} data-testid={id("submit")}>
            {busy ? "Signing in…" : "Sign in as QA engineer"}
          </button>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onCancel} disabled={busy} data-testid={id("cancel")}>
            Cancel
          </button>
        </form>
        <p className="text-sm text-secondary" style={{ margin: "6px 0 0" }}>
          Demo QA engineer account: {DEMO_QA_ENGINEER_EMAIL} (password: see the seeded demo users in the backend). Signing in
          replaces the passenger demo session in this browser. Sign-in is switched off in the public production demo.
        </p>
        {signInError && (
          <p className="text-sm" style={{ margin: "6px 0 0", color: "var(--danger)" }} data-testid={id("error")}>
            {signInError}
          </p>
        )}
      </div>
    </div>
  );
}
