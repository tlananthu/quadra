#include "MainWindow.h"
#include <QFileDialog>
#include <QHBoxLayout>
#include <QLabel>
#include <QPushButton>
#include <QStatusBar>
#include <QVBoxLayout>

namespace ps {

MainWindow::MainWindow(const QString& dataDir, QWidget* parent)
    : QMainWindow(parent), m_db(dataDir)
{
    setWindowTitle(QString("PhotoShelf %1").arg(APP_VERSION));
    resize(1340, 840);
    m_db.open();
    m_roots = m_db.loadRoots();
    m_thumbCache = new ThumbCache(m_db.thumbDir(), 2000, this);
    buildUi();
    refreshNav();
    loadView("timeline");
}

void MainWindow::buildUi() {
    setStyleSheet(
        "QMainWindow, QWidget { background: #0f1115; color: #eef1f6; font-family: 'Segoe UI'; font-size: 13px; }"
        "QListWidget { background: #171a21; border-right: 1px solid #2a313f; padding: 8px; }"
        "QListWidget::item { padding: 8px 10px; border-radius: 6px; }"
        "QListWidget::item:selected { background: rgba(99,145,255,0.2); color: #6391ff; font-weight: 600; }"
        "QLineEdit { background: #1f242e; border: 1px solid #2a313f; border-radius: 14px; padding: 6px 12px; }"
        "QPushButton { background: #171a21; border: 1px solid #2a313f; border-radius: 8px; padding: 6px 12px; }"
        "QPushButton:hover { background: #252b37; }"
    );

    auto* central = new QWidget(this);
    setCentralWidget(central);
    auto* outer = new QVBoxLayout(central);
    outer->setContentsMargins(0, 0, 0, 0);
    outer->setSpacing(0);

    auto* topBar = new QHBoxLayout();
    topBar->setContentsMargins(14, 10, 14, 10);
    auto* brand = new QLabel(QString("<b>PhotoShelf</b> <span style='color:#6391ff;'>%1</span>").arg(APP_VERSION));
    m_search = new QLineEdit();
    m_search->setPlaceholderText("Search filename, folder, place, camera...");
    m_search->setMaximumWidth(420);
    connect(m_search, &QLineEdit::returnPressed, this, [this] { loadView(m_currentView); });

    auto* bAdd = new QPushButton("+ Add Folder");
    connect(bAdd, &QPushButton::clicked, this, &MainWindow::onAddFolder);
    auto* bScan = new QPushButton("Scan");
    connect(bScan, &QPushButton::clicked, this, &MainWindow::onScanAll);

    topBar->addWidget(brand);
    topBar->addSpacing(20);
    topBar->addWidget(m_search, 1);
    topBar->addWidget(bAdd);
    topBar->addWidget(bScan);
    outer->addLayout(topBar);

    auto* body = new QHBoxLayout();
    body->setContentsMargins(0, 0, 0, 0);
    body->setSpacing(0);

    m_nav = new QListWidget();
    m_nav->setFixedWidth(220);
    connect(m_nav, &QListWidget::currentRowChanged, this, [this](int row) {
        if (auto* it = m_nav->item(row)) loadView(it->data(Qt::UserRole).toString());
    });
    body->addWidget(m_nav);

    m_stack = new QStackedWidget();
    m_grid = new PhotoGridWidget(m_thumbCache, &m_roots, this);
    m_viewer = new InlineViewer(&m_roots, this);
    connect(m_grid, &PhotoGridWidget::openItem, this, [this](int idx) {
        m_viewer->openItems(m_grid->items(), idx);
        m_stack->setCurrentWidget(m_viewer);
    });
    connect(m_viewer, &InlineViewer::backRequested, this, [this] {
        m_stack->setCurrentWidget(m_grid);
    });

    m_stack->addWidget(m_grid);
    m_stack->addWidget(m_viewer);
    body->addWidget(m_stack, 1);
    outer->addLayout(body, 1);
}

void MainWindow::refreshNav() {
    const auto c = m_db.loadCounts();
    m_nav->blockSignals(true);
    m_nav->clear();
    const QVector<QPair<QString, QString>> items = {
        {"timeline",  QString("Timeline (%1)").arg(c.active)},
        {"fav",       QString("Favourites (%1)").arg(c.fav)},
        {"hidden",    QString("Hidden / Confidential")},
        {"documents", QString("Docs & PDFs (%1)").arg(c.documents)},
        {"trash",     QString("Trash (%1)").arg(c.trashed)},
    };
    for (const auto& kv : items) {
        auto* it = new QListWidgetItem(kv.second, m_nav);
        it->setData(Qt::UserRole, kv.first);
    }
    m_nav->setCurrentRow(0);
    m_nav->blockSignals(false);
}

void MainWindow::loadView(const QString& viewKey) {
    m_currentView = viewKey;
    m_stack->setCurrentWidget(m_grid);
    QString where = "trashed = 0";
    QVariantList params;

    if (viewKey == "timeline") {
        where = "trashed = 0 AND id NOT IN (SELECT fileId FROM file_albums WHERE albumId = ?)";
        params << QString(HIDDEN_ALBUM_ID);
    } else if (viewKey == "fav") {
        where = "trashed = 0 AND fav = 1";
    } else if (viewKey == "hidden") {
        where = "trashed = 0 AND id IN (SELECT fileId FROM file_albums WHERE albumId = ?)";
        params << QString(HIDDEN_ALBUM_ID);
    } else if (viewKey == "documents") {
        where = "trashed = 0 AND (type = 'pdf' OR id IN (SELECT fileId FROM file_tags WHERE tag IN ('document','id_document','screenshot','pdf')))";
    } else if (viewKey == "trash") {
        where = "trashed = 1";
    }

    const QString q = m_search->text().trimmed();
    if (!q.isEmpty()) {
        where += " AND (name LIKE ? OR folder LIKE ? OR placeCity LIKE ? OR camera LIKE ?)";
        const QString pat = "%" + q + "%";
        params << pat << pat << pat << pat;
    }

    const auto recs = m_db.queryFiles(where, params, 2000);
    m_grid->setItems(recs, m_groupBy, true);
    statusBar()->showMessage(QString("Loaded %1 item(s) from %2").arg(recs.size()).arg(m_db.dbPath()));
}

void MainWindow::onAddFolder() {
    const QString dir = QFileDialog::getExistingDirectory(this, "Select Photo Folder");
    if (dir.isEmpty()) return;
    if (m_db.addRoot(dir)) {
        m_roots = m_db.loadRoots();
        onScanAll();
    }
}

void MainWindow::onScanAll() {
    int total = 0;
    for (auto it = m_roots.cbegin(); it != m_roots.cend(); ++it) {
        total += m_db.scanRoot(it.key());
    }
    refreshNav();
    loadView(m_currentView);
    statusBar()->showMessage(QString("Scan complete: %1 new file(s) indexed.").arg(total), 5000);
}

} // namespace ps
