import { Badge } from '../common';
import type { WorkbenchStockRisk } from '../../api/workbench';

export function StockRiskBadge({ risk, className = '' }: { risk?: WorkbenchStockRisk | null; className?: string }) {
  if (!risk) return null;
  return (
    <Badge
      variant="danger"
      className={className}
      title={`${risk.title}${risk.date ? `（${risk.date}）` : ''}`}
    >
      风险：{risk.label}
    </Badge>
  );
}
