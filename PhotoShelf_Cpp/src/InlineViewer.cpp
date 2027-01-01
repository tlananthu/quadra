#include "InlineViewer.h"
#include <QHBoxLayout>
#include <QImageReader>
#include <QKeyEvent>
#include <QPushButton>
#include <QVBoxLayout>

namespace ps {

InlineViewer::InlineViewer(const QHash<QString, RootInfo>* roots, QWidget* parent)
    : QWidget(parent), m_roots(roots)
{
    setFocusPolicy(Qt::StrongFocus);
    auto* root = new QVBoxLayout(this);
    root->setContentsMargins(0, 0, 0, 0);

    auto* bar = new QHBoxLayout();
    bar->setContentsMargins(14, 8, 14, 8);
    auto* bBack = new QPushButton("<- Back");
    connect(bBack, &QPushButton::clicked, this, &InlineViewer::backRequested);
    m_title = new QLabel();
    m_title->setStyleSheet("font-weight: 600; font-size: 14px;");
    auto* bPrev = new QPushButton("< Prev");
    auto* bNext = new QPushButton("Next >");
    connect(bPrev, &QPushButton::clicked, this, [this] { step(-1); });
    connect(bNext, &QPushButton::clicked, this, [this] { step(1); });
    bar->addWidget(bBack);
    bar->addWidget(m_title, 1);
    bar->addWidget(bPrev);
    bar->addWidget(bNext);
    root->addLayout(bar);

    m_imgLabel = new QLabel();
    m_imgLabel->setAlignment(Qt::AlignCenter);
    m_imgLabel->setStyleSheet("background: #07080b;");
    root->addWidget(m_imgLabel, 1);
}

void InlineViewer::openItems(const QVector<FileRecord>& items, int startIdx) {
    m_items = items;
    m_idx = qBound(0, startIdx, qMax(0, m_items.size() - 1));
    loadCurrent();
    setFocus();
}

void InlineViewer::step(int delta) {
    if (m_items.isEmpty()) return;
    m_idx = (m_idx + delta + m_items.size()) % m_items.size();
    loadCurrent();
}

void InlineViewer::loadCurrent() {
    if (m_idx < 0 || m_idx >= m_items.size()) return;
    const auto& r = m_items[m_idx];
    m_title->setText(QString("%1  (%2 / %3)").arg(r.name).arg(m_idx + 1).arg(m_items.size()));
    const QString fullPath = m_roots->value(r.rootId).path + "/" + r.relPath;
    QImageReader reader(fullPath);
    reader.setAutoTransform(true);
    QImage img = reader.read();
    m_origPm = img.isNull() ? QPixmap() : QPixmap::fromImage(img);
    renderPixmap();
}

void InlineViewer::renderPixmap() {
    if (m_origPm.isNull()) {
        m_imgLabel->setPixmap(QPixmap());
        m_imgLabel->setText("Preview unavailable (video/PDF or offline drive).");
        return;
    }
    m_imgLabel->setPixmap(m_origPm.scaled(m_imgLabel->size() - QSize(16, 16), Qt::KeepAspectRatio, Qt::SmoothTransformation));
}

void InlineViewer::resizeEvent(QResizeEvent* e) {
    QWidget::resizeEvent(e);
    renderPixmap();
}

void InlineViewer::keyPressEvent(QKeyEvent* e) {
    if (e->key() == Qt::Key_Escape) emit backRequested();
    else if (e->key() == Qt::Key_Left) step(-1);
    else if (e->key() == Qt::Key_Right) step(1);
    else QWidget::keyPressEvent(e);
}

} // namespace ps
