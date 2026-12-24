/* ============================================================
   Skeleton Loader — JS Module  
   URL-pattern matching + page-specific skeleton HTML templates
   ============================================================ */

(function () {
  'use strict';

  // ── URL → Skeleton Type Mapping ──────────────────────────

  const ROUTE_MAP = [
    // Dashboard
    { pattern: /^\/dashboard\/?$/,                 type: 'dashboard' },

    // Analytics
    { pattern: /^\/analytics\/(cashflow\/|net-worth\/|mom\/)?$/, type: 'analytics' },
    { pattern: /^\/year-in-review/,                type: 'analytics' },

    // Calendar
    { pattern: /^\/calendar/,                      type: 'calendar' },

    // Detail pages (must come before list patterns)
    { pattern: /^\/accounts\/\d+\/?$/,             type: 'detail' },
    { pattern: /^\/goals\/\d+\/?$/,                type: 'detail' },
    { pattern: /^\/loans\/\d+\/?$/,                type: 'detail' },

    // Form pages (create / edit)
    { pattern: /^\/expenses\/add/,                 type: 'form' },
    { pattern: /^\/expenses\/\d+\/edit/,           type: 'form' },
    { pattern: /^\/income\/add/,                   type: 'form' },
    { pattern: /^\/income\/\d+\/edit/,             type: 'form' },
    { pattern: /^\/accounts\/add/,                 type: 'form' },
    { pattern: /^\/accounts\/\d+\/edit/,           type: 'form' },
    { pattern: /^\/category\/add/,                 type: 'form' },
    { pattern: /^\/category\/\d+\/edit/,           type: 'form' },
    { pattern: /^\/transfers\/add/,                type: 'form' },
    { pattern: /^\/transfers\/\d+\/edit/,          type: 'form' },
    { pattern: /^\/recurring\/create/,             type: 'form' },
    { pattern: /^\/recurring\/\d+\/edit/,          type: 'form' },
    { pattern: /^\/goals\/add/,                    type: 'form' },
    { pattern: /^\/goals\/\d+\/edit/,              type: 'form' },
    { pattern: /^\/goals\/contribution/,           type: 'form' },
    { pattern: /^\/settings\/currency/,            type: 'form' },
    { pattern: /^\/settings\/language/,            type: 'form' },
    { pattern: /^\/settings\/profile/,             type: 'form' },
    { pattern: /^\/contact/,                       type: 'form' },
    { pattern: /^\/onboarding/,                    type: 'form' },
    { pattern: /^\/upload/,                        type: 'form' },
    { pattern: /^\/account\/delete/,               type: 'form' },
    { pattern: /^\/loans\/add/,                    type: 'form' },
    { pattern: /^\/loans\/\d+\/edit/,              type: 'form' },
    { pattern: /^\/loans\/\d+\/repayment/,         type: 'form' },
    { pattern: /^\/loans\/\d+\/rate-update/,       type: 'form' },
    { pattern: /^\/capital-events\/add/,           type: 'form' },
    { pattern: /^\/capital-events\/\d+\/edit/,     type: 'form' },

    // Card grid pages
    { pattern: /^\/goals\/?$/,                     type: 'card-grid' },
    { pattern: /^\/recurring\/?$/,                 type: 'card-grid' },
    { pattern: /^\/pricing/,                       type: 'card-grid' },

    // Settings-layout pages (extends settings_base.html)
    { pattern: /^\/budget\/?$/,                    type: 'settings' },
    { pattern: /^\/income\/list/,                  type: 'settings' },
    { pattern: /^\/category\/list/,                type: 'settings' },
    { pattern: /^\/accounts\/list/,                type: 'settings' },
    { pattern: /^\/transfers\/?$/,                 type: 'settings' },
    { pattern: /^\/settings/,                      type: 'settings' },

    // Table list pages
    { pattern: /^\/expenses\/?$/,                  type: 'table-list' },
    { pattern: /^\/notifications/,                 type: 'table-list' },
    { pattern: /^\/recurring\/manage/,             type: 'table-list' },
    { pattern: /^\/export/,                        type: 'table-list' },
    { pattern: /^\/transactions\/?$/,              type: 'table-list' },
    { pattern: /^\/capital-events\/?$/,            type: 'table-list' },
    { pattern: /^\/loans\/?$/,                     type: 'table-list' },
  ];

  function getSkeletonType(url) {
    try {
      var pathname = new URL(url, window.location.origin).pathname;
      for (var i = 0; i < ROUTE_MAP.length; i++) {
        if (ROUTE_MAP[i].pattern.test(pathname)) {
          return ROUTE_MAP[i].type;
        }
      }
    } catch (e) { /* ignore */ }
    return 'generic';
  }

  // ── Skeleton HTML Builders ───────────────────────────────

  function b(classes) {
    return '<div class="skeleton-block ' + classes + '"></div>';
  }

  function buildDashboard() {
    var isMobile = window.innerWidth < 992;
    var mode = 'daily';
    try {
      var savedMode = localStorage.getItem('tmr_dashboard_mode');
      if (savedMode === 'full') {
        mode = 'full';
      }
      var urlParams = new URLSearchParams(window.location.search);
      var urlMode = urlParams.get('mode');
      if (urlMode === 'full' || urlMode === 'daily') {
        mode = urlMode;
      }
    } catch (e) {}

    if (mode === 'full') {
      return buildFullDashboard(isMobile);
    } else {
      return buildDailyDashboard(isMobile);
    }
  }

  function buildDailyDashboard(isMobile) {
    var trendsHtml = '';
    if (isMobile) {
      trendsHtml = '<div class="mb-4">' +
        buildTrendCard() + buildTrendCard() + buildTrendCard() +
      '</div>';
    } else {
      trendsHtml = '<div class="sk-grid-3 mb-4">' +
        buildTrendCard() + buildTrendCard() + buildTrendCard() +
      '</div>';
    }

    var insightCard = '<div class="sk-card mb-4" style="padding:12px 16px">' +
      '<div style="display:flex;align-items:center;gap:12px">' +
        b('sk-h-32 sk-rounded-circle" style="width:32px;flex-shrink:0') +
        '<div style="flex:1">' + b('sk-h-12 sk-w-60" style="margin-bottom:6px') + b('sk-h-10 sk-w-80') + '</div>' +
      '</div>' +
    '</div>';

    var activityCard = '<div class="sk-card mb-4" style="padding:0">' +
      '<div style="padding:14px 20px;border-bottom:1px solid rgba(0,0,0,0.05);display:flex;justify-content:space-between">' +
        b('sk-h-16" style="width:120px') +
        b('sk-h-12" style="width:80px') +
      '</div>' +
      '<div style="padding:0 20px">' +
        buildListItem() + buildListItem() + buildListItem() +
      '</div>' +
    '</div>';

    var categoryCard = '<div class="sk-card mb-4">' +
      b('sk-h-16" style="width:110px;margin-bottom:16px') +
      buildProgressItem() + buildProgressItem() + buildProgressItem() +
    '</div>';

    if (isMobile) {
      return '' +
        trendsHtml +
        insightCard +
        activityCard +
        categoryCard +
        '<div style="text-align:center;margin-top:20px;margin-bottom:20px">' +
          b('sk-h-38 sk-rounded-pill" style="width:180px;display:inline-block') +
        '</div>';
    } else {
      return '' +
        trendsHtml +
        '<div style="display:grid;grid-template-columns:3fr 2fr;gap:1.5rem;align-items:start">' +
          '<div>' +
            insightCard +
            activityCard +
            '<div style="text-align:center;margin-top:20px;margin-bottom:20px">' +
              b('sk-h-38 sk-rounded-pill" style="width:220px;display:inline-block') +
            '</div>' +
          '</div>' +
          '<div>' +
            categoryCard +
          '</div>' +
        '</div>';
    }
  }

  function buildFullDashboard(isMobile) {
    var topBar = '<div class="sk-filter-bar mb-4" style="justify-content:space-between">' +
      b('sk-h-32" style="width:130px') +
      '<div style="display:flex;gap:8px">' +
        b('sk-h-32" style="width:32px') +
        b('sk-h-32" style="width:32px') +
        b('sk-h-32 sk-rounded-pill" style="width:100px') +
      '</div>' +
    '</div>';

    var netWorthCard = '<div class="sk-card h-100">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px">' +
        '<div>' + b('sk-h-14" style="width:120px;margin-bottom:6px') + b('sk-h-10" style="width:200px') + '</div>' +
        b('sk-h-10" style="width:60px') +
      '</div>' +
      b('sk-h-38 sk-w-60" style="margin-bottom:12px') +
      '<div style="display:flex;gap:8px;align-items:center;margin-bottom:16px">' +
        b('sk-h-10" style="width:80px') +
        b('sk-h-12 sk-rounded-pill" style="width:40px') +
      '</div>' +
      b('sk-h-50 sk-w-100') +
      (isMobile ? 
        '<div style="border-top:1px solid rgba(0,0,0,0.05);margin-top:16px;padding-top:16px;display:flex;justify-content:space-around;text-align:center">' +
          '<div>' + b('sk-h-14" style="width:50px;margin-bottom:4px') + b('sk-h-8" style="width:40px') + '</div>' +
          '<div>' + b('sk-h-14" style="width:50px;margin-bottom:4px') + b('sk-h-8" style="width:40px') + '</div>' +
          '<div>' + b('sk-h-14" style="width:50px;margin-bottom:4px') + b('sk-h-8" style="width:40px') + '</div>' +
          '<div>' + b('sk-h-14" style="width:50px;margin-bottom:4px') + b('sk-h-8" style="width:40px') + '</div>' +
        '</div>' : '') +
    '</div>';

    var smartInsightsCard = '<div class="sk-card h-100">' +
      b('sk-h-14" style="width:140px;margin-bottom:20px') +
      buildListItem() + buildListItem() +
    '</div>';

    var layer2 = '';
    if (isMobile) {
      layer2 = '<div class="mb-4">' + netWorthCard + '</div>' +
               '<div class="mb-4">' + smartInsightsCard + '</div>';
    } else {
      layer2 = '<div class="sk-grid-2 mb-4">' + netWorthCard + smartInsightsCard + '</div>';
    }

    var spendingPaceCard = '<div class="sk-card h-100">' +
      '<div style="display:flex;justify-content:space-between;margin-bottom:16px">' +
        b('sk-h-14" style="width:110px') +
        b('sk-h-12 sk-rounded-pill" style="width:65px') +
      '</div>' +
      '<div style="display:flex;gap:12px;margin-bottom:16px;border-bottom:1px solid rgba(0,0,0,0.05);padding-bottom:8px">' +
        b('sk-h-10" style="width:40px') + b('sk-h-10" style="width:40px') +
      '</div>' +
      b('sk-h-24 sk-w-50" style="margin-bottom:6px') +
      b('sk-h-10 sk-w-70" style="margin-bottom:16px') +
      b('sk-h-8 sk-rounded-pill sk-w-100" style="margin-bottom:16px') +
      '<div class="sk-grid-2">' +
        '<div class="sk-card" style="padding:10px;background:rgba(0,0,0,0.02)">' + b('sk-h-16 sk-w-50" style="margin-bottom:4px') + b('sk-h-8" style="width:70px') + '</div>' +
        '<div class="sk-card" style="padding:10px;background:rgba(0,0,0,0.02)">' + b('sk-h-16 sk-w-50" style="margin-bottom:4px') + b('sk-h-8" style="width:70px') + '</div>' +
      '</div>' +
    '</div>';

    var assetAllocationCard = '<div class="sk-card h-100">' +
      b('sk-h-14" style="width:120px;margin-bottom:16px') +
      '<div style="display:flex;justify-content:center;margin-bottom:16px">' +
        b('sk-h-120 sk-rounded-circle" style="width:120px') +
      '</div>' +
      '<div style="display:flex;justify-content:center;gap:16px;flex-wrap:wrap">' +
        '<div>' + b('sk-h-8" style="width:40px;margin-bottom:4px') + b('sk-h-10" style="width:60px') + '</div>' +
        '<div>' + b('sk-h-8" style="width:40px;margin-bottom:4px') + b('sk-h-10" style="width:60px') + '</div>' +
        '<div>' + b('sk-h-8" style="width:40px;margin-bottom:4px') + b('sk-h-10" style="width:60px') + '</div>' +
      '</div>' +
    '</div>';

    var financialHealthCard = '<div class="sk-card h-100">' +
      '<div style="display:flex;justify-content:space-between;margin-bottom:16px">' +
        b('sk-h-14" style="width:130px') +
        b('sk-h-12 sk-rounded-pill" style="width:60px') +
      '</div>' +
      b('sk-h-24 sk-w-40" style="margin-bottom:4px') +
      b('sk-h-10 sk-w-60" style="margin-bottom:16px') +
      b('sk-h-8 sk-rounded-pill sk-w-100" style="margin-bottom:16px') +
      '<div style="display:flex;justify-content:space-between;margin-bottom:8px">' +
        b('sk-h-10" style="width:80px') + b('sk-h-10" style="width:60px') +
      '</div>' +
      '<div style="display:flex;justify-content:space-between">' +
        b('sk-h-10" style="width:80px') + b('sk-h-10" style="width:60px') +
      '</div>' +
    '</div>';

    var layer3 = '';
    if (isMobile) {
      layer3 = '<div class="mb-4">' + spendingPaceCard + '</div>' +
               '<div class="mb-4">' + assetAllocationCard + '</div>' +
               '<div class="mb-4">' + financialHealthCard + '</div>';
    } else {
      layer3 = '<div class="sk-grid-3 mb-4">' + spendingPaceCard + assetAllocationCard + financialHealthCard + '</div>';
    }

    var analysisHeader = '<div style="margin-top:24px;margin-bottom:16px">' +
      b('sk-h-16" style="width:160px') +
    '</div>';

    var trendChartCard = '<div class="sk-card h-100">' +
      b('sk-h-14" style="width:100px;margin-bottom:16px') +
      b('sk-h-200 sk-w-100') +
    '</div>';

    var topCategoriesCard = '<div class="sk-card h-100">' +
      b('sk-h-14" style="width:120px;margin-bottom:16px') +
      buildProgressItem() + buildProgressItem() + buildProgressItem() + buildProgressItem() +
    '</div>';

    var layer4 = '';
    if (isMobile) {
      layer4 = '<div class="mb-4">' + trendChartCard + '</div>' +
               '<div class="mb-4">' + topCategoriesCard + '</div>';
    } else {
      layer4 = '<div class="sk-grid-2 mb-4">' + trendChartCard + topCategoriesCard + '</div>';
    }

    var categoryDistributionCard = '<div class="sk-card h-100">' +
      b('sk-h-14" style="width:150px;margin-bottom:16px') +
      b('sk-h-200 sk-w-100') +
    '</div>';

    var recentActivityCard = '<div class="sk-card h-100">' +
      '<div style="display:flex;justify-content:space-between;margin-bottom:16px">' +
        b('sk-h-14" style="width:110px') +
        b('sk-h-12" style="width:30px') +
      '</div>' +
      buildListItem() + buildListItem() + buildListItem() + buildListItem() +
    '</div>';

    var layer5 = '';
    if (isMobile) {
      layer5 = '<div class="mb-4">' + categoryDistributionCard + '</div>' +
               '<div class="mb-4">' + recentActivityCard + '</div>';
    } else {
      layer5 = '<div class="sk-grid-2 mb-4">' + categoryDistributionCard + recentActivityCard + '</div>';
    }

    return '' +
      topBar +
      layer2 +
      layer3 +
      analysisHeader +
      layer4 +
      layer5;
  }

  function buildTrendCard() {
    return '<div class="sk-card" style="margin-bottom: 12px; min-height: 140px; display:flex; flex-direction:column; justify-content:space-between">' +
      '<div>' +
        '<div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">' +
          b('sk-h-12 sk-rounded-circle" style="width:12px;flex-shrink:0') +
          b('sk-h-10" style="width:100px') +
        '</div>' +
        b('sk-h-24 sk-w-50" style="margin-bottom:8px') +
        b('sk-h-10 sk-w-70') +
      '</div>' +
      '<div style="border-top:1px solid rgba(0,0,0,0.05);padding-top:8px;display:flex;justify-content:space-between;align-items:center">' +
        b('sk-h-8" style="width:80px') +
        b('sk-h-8" style="width:50px') +
      '</div>' +
    '</div>';
  }

  function buildListItem() {
    return '<div style="display:flex;align-items:center;gap:12px;padding:12px 0;border-bottom:1px solid rgba(0,0,0,0.03)">' +
      b('sk-h-40 sk-rounded-circle" style="width:40px;flex-shrink:0') +
      '<div style="flex:1">' + b('sk-h-12 sk-w-40" style="margin-bottom:6px') + b('sk-h-10 sk-w-60') + '</div>' +
      b('sk-h-12" style="width:50px') +
    '</div>';
  }

  function buildProgressItem() {
    return '<div style="margin-bottom:16px">' +
      '<div style="display:flex;justify-content:space-between;margin-bottom:6px">' +
        b('sk-h-10" style="width:60px') +
        b('sk-h-10" style="width:30px') +
      '</div>' +
      b('sk-h-8 sk-rounded-pill sk-w-100" style="margin-bottom:4px') +
    '</div>';
  }

  function buildStatCard() {
    return '<div class="sk-card">' +
      b('sk-h-10 sk-w-60" style="margin-bottom:10px') +
      b('sk-h-24 sk-w-50') +
    '</div>';
  }

  function buildTableList() {
    return '' +
      // Header
      '<div class="sk-header">' +
        '<div class="sk-header-left">' +
          b('sk-h-24" style="width:200px') +
          b('sk-h-10" style="width:280px') +
        '</div>' +
        b('sk-h-32 sk-rounded-pill" style="width:120px') +
      '</div>' +
      // Filter bar
      '<div class="sk-filter-bar">' +
        b('sk-h-32" style="width:130px') +
        b('sk-h-32" style="width:130px') +
        b('sk-h-32" style="width:130px') +
        b('sk-h-32 sk-rounded-pill" style="width:80px') +
      '</div>' +
      // Stats
      '<div class="sk-stats-row">' +
        '<div class="sk-stat-box">' + b('sk-h-8 sk-w-60') + b('sk-h-16 sk-w-40') + '</div>' +
        '<div class="sk-stat-box">' + b('sk-h-8 sk-w-60') + b('sk-h-16 sk-w-50') + '</div>' +
      '</div>' +
      // Table
      buildTable(5, 5);
  }

  function buildTable(cols, rows) {
    var html = '<div class="sk-table">';
    // Header
    html += '<div class="sk-table-header">';
    for (var c = 0; c < cols; c++) {
      var w = c === 0 ? '15%' : (c === cols - 1 ? '10%' : Math.floor(65 / (cols - 2)) + '%');
      html += b('sk-h-12" style="flex:0 0 ' + w);
    }
    html += '</div>';
    // Rows
    for (var r = 0; r < rows; r++) {
      html += '<div class="sk-table-row">';
      for (var c2 = 0; c2 < cols; c2++) {
        var w2 = c2 === 0 ? '15%' : (c2 === cols - 1 ? '10%' : Math.floor(65 / (cols - 2)) + '%');
        var rw = (70 + Math.floor(Math.random() * 30));
        html += '<div style="flex:0 0 ' + w2 + '">' + b('sk-h-12" style="width:' + rw + '%') + '</div>';
      }
      html += '</div>';
    }
    html += '</div>';
    return html;
  }

  function buildCardGrid() {
    return '' +
      // Header
      '<div class="sk-header">' +
        '<div class="sk-header-left">' +
          b('sk-h-24" style="width:180px') +
          b('sk-h-10" style="width:320px') +
        '</div>' +
        b('sk-h-32 sk-rounded-pill" style="width:100px') +
      '</div>' +
      // Summary card
      '<div class="sk-card mb-4">' +
        '<div style="display:flex;justify-content:space-between;align-items:center">' +
          '<div>' + b('sk-h-10 sk-w-60" style="width:140px;margin-bottom:6px') + b('sk-h-24" style="width:180px') + '</div>' +
          '<div>' + b('sk-h-10 sk-w-60" style="width:140px;margin-bottom:6px') + b('sk-h-20" style="width:160px') + '</div>' +
        '</div>' +
      '</div>' +
      // 3 cards
      '<div class="sk-grid-3">' +
        buildContentCard() + buildContentCard() + buildContentCard() +
      '</div>';
  }

  function buildContentCard() {
    return '<div class="sk-card">' +
      '<div style="display:flex;align-items:center;gap:12px;margin-bottom:16px">' +
        b('sk-h-40 sk-rounded-circle" style="width:40px;flex-shrink:0') +
        '<div style="flex:1">' + b('sk-h-14 sk-w-60" style="margin-bottom:6px') + b('sk-h-10 sk-w-80') + '</div>' +
      '</div>' +
      b('sk-h-8 sk-w-100" style="margin-bottom:12px;border-radius:8px') +
      '<div style="display:flex;justify-content:space-between;margin-top:12px">' +
        b('sk-h-32 sk-rounded-pill" style="width:90px') +
        '<div style="display:flex;gap:8px">' +
          b('sk-h-32" style="width:32px') +
          b('sk-h-32" style="width:32px') +
        '</div>' +
      '</div>' +
    '</div>';
  }

  function buildAnalytics() {
    return '' +
      // Header
      '<div class="sk-header">' +
        '<div class="sk-header-left">' +
          b('sk-h-24" style="width:220px') +
          b('sk-h-10" style="width:340px') +
        '</div>' +
        '<div style="display:flex;gap:8px">' +
          b('sk-h-32 sk-rounded-pill" style="width:100px') +
          b('sk-h-32" style="width:100px') +
        '</div>' +
      '</div>' +
      // Section 1
      '<div style="display:flex;align-items:center;gap:8px;margin-bottom:16px">' +
        b('sk-h-32 sk-rounded-circle" style="width:32px;flex-shrink:0') +
        b('sk-h-16" style="width:160px') +
      '</div>' +
      b('sk-h-10 sk-w-70" style="margin-bottom:20px') +
      // Health card
      '<div class="sk-card mb-4">' +
        '<div style="display:flex;align-items:center;gap:24px;flex-wrap:wrap">' +
          b('sk-h-120 sk-rounded-circle" style="width:120px;flex-shrink:0') +
          '<div style="flex:1;min-width:200px">' +
            b('sk-h-20 sk-w-40" style="margin-bottom:8px') +
            b('sk-h-12 sk-w-80" style="margin-bottom:12px') +
            b('sk-h-8 sk-w-100" style="border-radius:8px') +
          '</div>' +
        '</div>' +
      '</div>' +
      // 2 charts
      '<div class="sk-grid-2 mb-4">' +
        '<div class="sk-chart">' +
          '<div class="sk-chart-header">' + b('sk-h-14 sk-w-40') + '</div>' +
          b('sk-h-250 sk-w-100') +
        '</div>' +
        '<div class="sk-chart">' +
          '<div class="sk-chart-header">' + b('sk-h-14 sk-w-40') + '</div>' +
          b('sk-h-250 sk-w-100') +
        '</div>' +
      '</div>' +
      // Section 2
      '<div style="display:flex;align-items:center;gap:8px;margin-bottom:16px;margin-top:24px">' +
        b('sk-h-32 sk-rounded-circle" style="width:32px;flex-shrink:0') +
        b('sk-h-16" style="width:180px') +
      '</div>' +
      // Wide chart
      '<div class="sk-chart">' +
        '<div class="sk-chart-header">' + b('sk-h-14 sk-w-30') + '</div>' +
        b('sk-h-250 sk-w-100') +
      '</div>';
  }

  function buildDetail() {
    return '' +
      // Breadcrumb
      '<div class="sk-breadcrumb">' +
        b('sk-h-10" style="width:60px') +
        '<span class="sk-breadcrumb-sep">›</span>' +
        b('sk-h-10" style="width:60px') +
        '<span class="sk-breadcrumb-sep">›</span>' +
        b('sk-h-10" style="width:80px') +
      '</div>' +
      // Header
      '<div class="sk-header" style="margin-bottom:1.5rem">' +
        '<div class="sk-header-left">' +
          b('sk-h-24" style="width:200px') +
          b('sk-h-12" style="width:160px') +
        '</div>' +
        '<div style="display:flex;gap:8px">' +
          b('sk-h-38 sk-rounded-pill" style="width:110px') +
          b('sk-h-38 sk-rounded-pill" style="width:110px') +
        '</div>' +
      '</div>' +
      // Stat cards row
      '<div style="display:flex;gap:1rem;margin-bottom:1.5rem;flex-wrap:wrap">' +
        '<div class="sk-card" style="flex:1;min-width:150px">' +
          b('sk-h-10 sk-w-60" style="margin-bottom:8px') +
          b('sk-h-24 sk-w-50') +
        '</div>' +
        '<div class="sk-card" style="flex:2;min-width:250px">' +
          b('sk-h-10 sk-w-30" style="margin-bottom:8px') +
          b('sk-h-120 sk-w-100') +
        '</div>' +
      '</div>' +
      // Table
      buildTable(5, 6);
  }

  function buildForm() {
    return '' +
      '<div style="max-width:580px;margin:0 auto">' +
        // Header
        '<div class="sk-header" style="margin-bottom:2rem">' +
          b('sk-h-20" style="width:160px') +
          b('sk-h-32 sk-rounded-pill" style="width:130px') +
        '</div>' +
        // Two-col row
        '<div style="display:flex;gap:1rem;margin-bottom:1.25rem">' +
          '<div style="flex:5">' +
            '<div class="sk-form-group">' +
              b('sk-h-12 sk-w-30 sk-label') +
              b('sk-h-40 sk-w-100') +
            '</div>' +
          '</div>' +
          '<div style="flex:7">' +
            '<div class="sk-form-group">' +
              b('sk-h-12 sk-w-30 sk-label') +
              b('sk-h-40 sk-w-100') +
            '</div>' +
          '</div>' +
        '</div>' +
        // Single fields
        '<div class="sk-form-group">' +
          b('sk-h-12 sk-w-25 sk-label') +
          b('sk-h-40 sk-w-100') +
        '</div>' +
        '<div class="sk-form-group">' +
          b('sk-h-12 sk-w-20 sk-label') +
          b('sk-h-40 sk-w-100') +
        '</div>' +
        // More options link
        b('sk-h-12" style="width:110px;margin-bottom:1.5rem') +
        // Action buttons
        '<div style="display:flex;justify-content:flex-end;gap:12px;margin-top:2rem">' +
          b('sk-h-38 sk-rounded-pill" style="width:100px') +
          b('sk-h-38 sk-rounded-pill" style="width:100px') +
        '</div>' +
      '</div>';
  }

  function buildSettings() {
    return '' +
      // Horizontal nav items
      '<div style="display:flex; gap:16px; margin-bottom:2rem; overflow:hidden; border-bottom:1px solid rgba(0,0,0,0.05); padding-bottom:12px;">' +
        b('sk-h-32 sk-rounded-pill" style="width:100px') +
        b('sk-h-32 sk-rounded-pill" style="width:80px') +
        b('sk-h-32 sk-rounded-pill" style="width:90px') +
        b('sk-h-32 sk-rounded-pill" style="width:110px') +
        b('sk-h-32 sk-rounded-pill" style="width:70px') +
      '</div>' +
      // Content Area
      '<div class="sk-settings-content">' +
        '<div class="sk-header">' +
          '<div class="sk-header-left">' +
            b('sk-h-24" style="width:180px') +
            b('sk-h-10" style="width:300px') +
          '</div>' +
          b('sk-h-32 sk-rounded-pill" style="width:110px') +
        '</div>' +
        buildTable(4, 6) +
      '</div>';
  }


  function buildCalendar() {
    return '' +
      // Header
      '<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin-bottom:1rem">' +
        '<div style="display:flex;align-items:center;gap:12px">' +
          b('sk-h-32" style="width:32px;border-radius:8px') +
          b('sk-h-24" style="width:200px') +
          b('sk-h-32" style="width:32px;border-radius:8px') +
        '</div>' +
        '<div style="display:flex;gap:8px">' +
          b('sk-h-32" style="width:180px;border-radius:8px') +
          b('sk-h-32 sk-rounded-pill" style="width:130px') +
        '</div>' +
      '</div>' +
      // Legend bar
      '<div style="display:flex;justify-content:space-between;align-items:center;padding:12px 0;border-bottom:1px solid rgba(0,0,0,0.05);margin-bottom:0">' +
        b('sk-h-16" style="width:250px') +
        '<div style="display:flex;gap:16px">' +
          b('sk-h-10" style="width:60px') +
          b('sk-h-10" style="width:60px') +
          b('sk-h-10" style="width:70px') +
        '</div>' +
      '</div>' +
      // Weekday headers
      '<div class="sk-calendar-weekdays">' +
        buildCalendarWeekdays() +
      '</div>' +
      // Calendar grid (5 rows × 7 cols)
      buildCalendarRows(5);
  }

  function buildCalendarWeekdays() {
    var days = ['S', 'M', 'T', 'W', 'T', 'F', 'S'];
    var html = '';
    for (var i = 0; i < 7; i++) {
      html += '<div>' + b('sk-h-10" style="width:24px') + '</div>';
    }
    return html;
  }

  function buildCalendarRows(rows) {
    var html = '';
    for (var r = 0; r < rows; r++) {
      html += '<div class="sk-calendar-grid">';
      for (var c = 0; c < 7; c++) {
        var isEmpty = (r === 0 && c < 2) || (r === rows - 1 && c > 4);
        if (isEmpty) {
          html += '<div class="sk-calendar-cell" style="opacity:0.3"></div>';
        } else {
          html += '<div class="sk-calendar-cell">' +
            b('sk-h-10" style="width:18px;margin-bottom:8px') +
            (Math.random() > 0.4 ? b('sk-h-10 sk-w-70" style="margin-bottom:4px') : '') +
            (Math.random() > 0.6 ? b('sk-h-10 sk-w-50') : '') +
          '</div>';
        }
      }
      html += '</div>';
    }
    return html;
  }

  function buildGeneric() {
    return '' +
      '<div class="sk-header">' +
        '<div class="sk-header-left">' +
          b('sk-h-24" style="width:200px') +
          b('sk-h-10" style="width:300px') +
        '</div>' +
        b('sk-h-32 sk-rounded-pill" style="width:100px') +
      '</div>' +
      '<div class="sk-stats-row">' +
        '<div class="sk-stat-box">' + b('sk-h-8 sk-w-60') + b('sk-h-16 sk-w-40') + '</div>' +
        '<div class="sk-stat-box">' + b('sk-h-8 sk-w-70') + b('sk-h-16 sk-w-50') + '</div>' +
      '</div>' +
      '<div class="sk-card">' +
        b('sk-h-14 sk-w-30" style="margin-bottom:16px') +
        b('sk-h-12 sk-w-80" style="margin-bottom:12px') +
        b('sk-h-12 sk-w-60" style="margin-bottom:12px') +
        b('sk-h-12 sk-w-70" style="margin-bottom:12px') +
        b('sk-h-12 sk-w-50') +
      '</div>';
  }

  // ── Builder Registry ─────────────────────────────────────

  var BUILDERS = {
    'dashboard':   buildDashboard,
    'table-list':  buildTableList,
    'card-grid':   buildCardGrid,
    'analytics':   buildAnalytics,
    'detail':      buildDetail,
    'form':        buildForm,
    'settings':    buildSettings,
    'calendar':    buildCalendar,
    'generic':     buildGeneric
  };

  // ── Phones ───────────────────────────────────────────────
  // Below the desktop breakpoint the placeholder has the shape of the phone page and sits under the bottom bar. Only a few
  // shapes, and nothing for what a page may not have (tips, insight lines). A page unlike all of them gets the plain one.

  var ID = '(\\d+|[0-9a-f]{8}-[0-9a-f-]{27})';
  var PHONE_ROUTES = [
    ['home',      '^/(dashboard/)?$'],
    ['list',      '^/(transactions|expenses|income/list|transfers|capital-events|recurring|notifications|category/list)/?$'],
    ['detail',    '^/(accounts|goals|loans)/' + ID + '/?$'],
    ['cards',     '^/(goals|loans)/?$'],
    ['form',      '^/(.+/(add|create|edit)|flows/.+|settings/(currency|language|profile))/?$'],
    ['menu',      '^/settings/?$'],
    ['analytics', '^/analytics/((cashflow|net-worth|mom)/)?$']
  ].map(function (r) { return [r[0], new RegExp(r[1])]; });

  function getPhoneShape(url) {
    try {
      var to = new URL(url, window.location.origin);
      var found = PHONE_ROUTES.filter(function (r) { return r[1].test(to.pathname); })[0];
      var shape = found ? found[0] : 'plain';
      // The detailed dashboard is a different page from the Simple one
      if (shape === 'home') {
        var mode = to.searchParams.get('mode') || localStorage.getItem('tmr_dashboard_mode');
        if (mode === 'full') return 'plain';
      }
      return shape;
    } catch (e) { return 'plain'; }
  }

  function bar(width, height, style) {
    return '<i class="skeleton-block" style="width:' + width + ';height:' + (height || 12) + 'px;' + (style || '') + '"></i>';
  }
  function pill(width, height) { return bar(width, height || 30, 'border-radius:999px'); }
  function box(inner, style) { return '<div class="skp-card" style="' + (style || '') + '">' + inner + '</div>'; }
  function line(items, style) { return '<div class="skp-row" style="' + (style || '') + '">' + items.join('') + '</div>'; }
  function stack(items, gap, style) { return '<div class="skp-col" style="gap:' + (gap || 8) + 'px;' + (style || '') + '">' + items.join('') + '</div>'; }
  function times(n, make) { var out = []; for (var i = 0; i < n; i++) out.push(make(i)); return out; }
  var APART = 'justify-content:space-between';

  function heading(width) {
    return stack([line([bar(width, 22), pill('72px', 34)], APART), bar('82%', 10), bar('48%', 10)], 9);
  }
  function listTools() {
    return box(bar('46%', 10), 'padding:13px 14px;border-radius:10px') + line([pill('96px'), pill('68px'), pill('112px')], 'gap:8px');
  }
  function entry(title, meta) {
    return box(line([bar('30px', 30, 'border-radius:9px'), stack([bar(title, 12), bar(meta, 9)], 8, 'flex:1'), bar('58px', 13)], 'gap:14px'));
  }
  function entries() {
    var day = line([bar('84px', 10), bar('44px', 10)], APART + ';margin-top:4px');
    return day + entry('46%', '62%') + entry('34%', '48%') + day + entry('52%', '70%') + entry('40%', '55%') + entry('30%', '50%');
  }
  function tiles() {
    return line(times(2, function () { return box(stack([bar('60%', 9), bar('78%', 17)]), 'flex:1'); }), 'gap:8px');
  }

  var PHONE = {
    home: function () {
      return stack([bar('38%', 9), bar('62%', 20)]) +
        box(line([bar('52%', 11), bar('50px', 10)], APART)) +
        box(stack([bar('34%', 9), bar('46%', 34), bar('88%', 10), bar('100%', 8, 'margin-top:6px'),
          line([bar('22%', 9), bar('28%', 9)], APART)], 10)) +
        box(line(times(3, function () { return stack([bar('60%', 9), bar('86%', 16), bar('50%', 8)], 8, 'flex:1'); }), 'gap:12px')) +
        box(stack([line([bar('44%', 12), bar('62px', 10)], APART),
          line(times(7, function () { return bar('30px', 30, 'border-radius:50%'); }), APART)], 16));
    },
    list: function () { return heading('50%') + bar('58%', 10) + listTools() + entries(); },
    detail: function () {
      return box(stack([line([bar('50%', 18), bar('30px', 30, 'border-radius:50%')], APART), pill('96px', 18),
          bar('30%', 9, 'margin-top:12px'), bar('44%', 30)], 10)) +
        bar('56%', 18, 'margin-top:6px') + bar('64%', 10) + listTools() + entries();
    },
    cards: function () {
      return heading('54%') + box(stack([bar('64px', 9), bar('80px', 18)]), 'width:max-content') + times(3, function () {
        return box(stack([bar('40%', 15), bar('32%', 9), line([bar('22%', 18), bar('38%', 11)], APART + ';margin-top:8px'),
          bar('100%', 8), pill('96px', 32)], 11));
      }).join('');
    },
    form: function () {
      var rule = '1px solid var(--bs-border-color)';
      return box(stack([bar('40%', 18)], 8, 'padding-bottom:14px;border-bottom:' + rule) +
        stack(['18%', '28%', '34%', '24%'].map(function (w) { return stack([bar(w, 9), box('', 'height:38px;border-radius:10px')]); }),
          18, 'margin-top:18px') +
        line([pill('70px', 36), pill('56px', 36)], 'justify-content:flex-end;gap:8px;margin-top:22px;padding-top:16px;border-top:' + rule));
    },
    menu: function () {
      var row = function (w) {
        return line([bar('18px', 18, 'border-radius:5px'), bar(w, 12), bar('10px', 10, 'margin-left:auto')], 'gap:14px;padding:14px 0');
      };
      return bar('38%', 22) + box(bar('46%', 10), 'padding:13px 14px;border-radius:10px') +
        [['34%', '46%'], ['32%', '24%', '36%'], ['28%', '30%', '26%']].map(function (group) {
          return bar('22%', 9, 'margin-top:6px') + box(group.map(row).join(''), 'padding:0 16px');
        }).join('');
    },
    analytics: function () {
      return heading('40%') + line(times(3, function () { return pill('30%', 28); }), APART) + line([pill('96px'), pill('68px')], 'gap:8px') +
        box(stack([bar('62%', 13), tiles(), tiles()], 14)) +
        box(stack([bar('52%', 13), line([50, 86, 40, 118, 70, 96].map(function (h) { return bar('11%', h); }),
          APART + ';align-items:flex-end;height:130px')], 18));
    },
    plain: function () {
      return heading('50%') + times(3, function () { return box(stack([bar('46%', 15), bar('80%', 10), bar('64%', 10)], 12)); }).join('');
    }
  };

  // ── Show / Hide API ──────────────────────────────────────

  var overlayEl = null;

  window.showSkeletonLoader = function (destinationUrl) {
    hideSkeletonInternal();

    var phone = window.innerWidth < 992;
    var type, builder;
    if (phone) {
      type = destinationUrl ? getPhoneShape(destinationUrl) : 'plain';
      // Without the bottom bar (signed out, the setup wizard) none of the app's shapes fits
      if (!document.querySelector('.mobile-bottom-nav')) type = 'plain';
      builder = PHONE[type];
    } else {
      type = destinationUrl ? getSkeletonType(destinationUrl) : 'generic';
      builder = BUILDERS[type] || BUILDERS['generic'];
    }

    // 1. Static Progress Bar (handled by base.html for speed, but we can nudge it here)
    var bar = document.getElementById('global-progress-bar');
    if (bar) {
        bar.classList.add('active');
    }

    // 2. Create Skeleton Overlay
    overlayEl = document.createElement('div');
    overlayEl.className = 'skeleton-overlay';
    overlayEl.id = 'skeleton-loader-overlay';
    if (phone) {
      overlayEl.className += ' sk-phone';
      overlayEl.setAttribute('data-shape', type);
      overlayEl.style.background = getComputedStyle(document.body).backgroundColor;      // the page's own, so nothing flashes
      if (!document.querySelector('.mobile-bottom-nav')) overlayEl.style.paddingTop = '64px';
    }
    overlayEl.innerHTML = '<div class="skeleton-inner">' + builder() + '</div>';
    document.body.appendChild(overlayEl);

    // Prevent body scroll while skeleton is visible
    document.body.style.overflow = 'hidden';
  };

  window.hideSkeletonLoader = function () {
    hideSkeletonInternal();
  };

  function hideSkeletonInternal() {
    // 1. Remove Overlay
    if (overlayEl && overlayEl.parentNode) {
      overlayEl.parentNode.removeChild(overlayEl);
    }
    overlayEl = null;

    // 2. Reset Static Progress Bar
    var bar = document.getElementById('global-progress-bar');
    if (bar) {
        bar.classList.remove('active');
        bar.style.width = '0';
    }

    document.body.style.overflow = '';
    
    // Safety cleanup
    var orphans = document.querySelectorAll('#skeleton-loader-overlay');
    for (var i = 0; i < orphans.length; i++) {
        if (orphans[i].parentNode) {
            orphans[i].parentNode.removeChild(orphans[i]);
        }
    }
  }

  // Auto-hide when page loads (handles bfcache, normal navigation)
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', hideSkeletonInternal);
  }

})();
