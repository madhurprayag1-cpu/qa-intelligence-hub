import type { LedgerTransaction } from "../types";
import { formatMoney } from "../utils/money";
import { LoadError, LoadingSkeleton } from "./DataState";

type FinTechStatementViewProps = {
  selectedAccountId: string;
  transactions: LedgerTransaction[];
  transactionsLoading: boolean;
  transactionsError: string | null;
  onRetry: () => void;
};

export function FinTechStatementView({
  selectedAccountId,
  transactions,
  transactionsLoading,
  transactionsError,
  onRetry,
}: FinTechStatementViewProps) {
  return (
    <div className="mt-3" data-testid="account-transactions-wrapper">
      <h4>Statement History for {selectedAccountId} ({transactions.length})</h4>
      {transactionsLoading ? (
        <LoadingSkeleton rows={2} label="Loading transactions…" testId="transactions-loading" />
      ) : transactionsError ? (
        <LoadError
          title="Transactions unavailable"
          message={transactionsError}
          onRetry={onRetry}
          testId="transactions-load-error"
        />
      ) : transactions.length === 0 ? (
        <p className="text-secondary text-sm mt-1">No transaction records found for this account.</p>
      ) : (
        <div className="table-responsive mt-2">
          <table className="data-table" data-testid="transactions-table">
            <thead>
              <tr>
                <th>Txn ID</th>
                <th>Counterparty</th>
                <th>Amount</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {transactions.map((tx) => (
                <tr key={tx.transaction_id}>
                  <td><code>{tx.transaction_id}</code></td>
                  <td>{tx.source_account_id === selectedAccountId ? `To ${tx.destination_account_id}` : `From ${tx.source_account_id}`}</td>
                  <td style={{ color: tx.source_account_id === selectedAccountId ? "var(--danger-strong-text)" : "var(--success-text)", fontWeight: 700 }}>
                    {tx.source_account_id === selectedAccountId ? "-" : "+"}{formatMoney(tx.amount, tx.currency)}
                  </td>
                  <td><span className="status-badge badge-active">{tx.status}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
