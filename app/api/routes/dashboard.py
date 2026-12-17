"""
GET /api/dashboard/summary   complaint counts for the summary panels, plus the busiest wards and categories
"""

from fastapi import APIRouter

from app.core.db import query, query_one

router = APIRouter(prefix='/dashboard', tags=['dashboard'])


@router.get('/summary')
def summary() -> dict:
    totals = query_one(
        """SELECT open_complaints AS openComplaints, resolved_complaints AS resolvedComplaints,
                  overdue_complaints AS overdueComplaints, received_last_7_days AS receivedLast7Days,
                  open_alerts AS openAlerts, critical_alerts AS criticalAlerts
           FROM dbo.vw_dashboard_summary"""
    ) or {}
    wards = query(
        """SELECT TOP 10 ward_code AS code, name_en AS name, name_mr AS nameMr, open_complaints AS openComplaints,
                  overdue_complaints AS overdueComplaints, last_7_days AS last7Days, open_alerts AS openAlerts
           FROM dbo.vw_ward_stats WHERE total_complaints > 0
           ORDER BY open_complaints DESC, last_7_days DESC"""
    )
    categories = query(
        """SELECT TOP 10 category_code AS code, name_en AS name, name_mr AS nameMr,
                  open_complaints AS openComplaints, total_complaints AS totalComplaints
           FROM dbo.vw_category_stats WHERE total_complaints > 0
           ORDER BY open_complaints DESC, total_complaints DESC"""
    )
    return {**totals, 'wards': wards, 'categories': categories}
