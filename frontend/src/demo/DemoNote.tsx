/** Label shown above a domain's forms while its saving steps run as a browser-only demo. */
export function DemoNote({ what }: { what: string }) {
  return (
    <p data-testid="domain-demo-note" style={{ fontSize: "13px", margin: "8px 0" }}>
      <strong>Demo mode.</strong> {what} The live server does not process these steps: results are worked out in
      your browser tab, kept only there, and gone when you close it.
    </p>
  );
}
