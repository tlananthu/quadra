#include "PhotoGridWidget.h"
#include <QDateTime>
#include <QMouseEvent>
#include <QPainter>
#include <QPainterPath>
#include <QScrollBar>
#include <QWheelEvent>

namespace ps {

PhotoGridWidget::PhotoGridWidget(ThumbCache* cache, const QHash<QString, RootInfo>* roots, QWidget* parent)
    : QAbstractScrollArea(parent), m_cache(cache), m_roots(roots)
{
    setFrameShape(QFrame::NoFrame);
    setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    connect(m_cache, &ThumbCache::ready, this, [this](const QString&) { viewport()->update(); });
}

void PhotoGridWidget::setItems(const QVector<FileRecord>& items, const QString& groupBy, bool resetScroll) {
    m_items = items;
    m_groupBy = groupBy;
    m_selectedIds.clear();
    rebuildLayout();
    if (resetScroll) verticalScrollBar()->setValue(0);
    viewport()->update();
    emit selectionChanged();
}

void PhotoGridWidget::setTileSize(int px) {
    m_tileSize = qBound(100, px, 260);
    rebuildLayout();
    viewport()->update();
}

void PhotoGridWidget::clearSelection() {
    m_selectedIds.clear();
    viewport()->update();
    emit selectionChanged();
}

QVector<FileRecord> PhotoGridWidget::selectedRecords() const {
    QVector<FileRecord> out;
    for (const auto& r : m_items) {
        if (m_selectedIds.contains(r.id)) out.append(r);
    }
    return out;
}

void PhotoGridWidget::rebuildLayout() {
    const int vpW = qMax(240, viewport()->width());
    const int usable = vpW - m_pad * 2;
    m_cols = qMax(2, (usable + m_gap) / (m_tileSize + m_gap));
    m_cell = (usable - m_gap * (m_cols - 1)) / m_cols;

    m_rows.clear();
    QVector<QPair<QString, QVector<int>>> groups;
    QHash<QString, int> gIndex;

    for (int i = 0; i < m_items.size(); ++i) {
        const auto& r = m_items[i];
        QString lbl = "Unknown Date";
        if (r.dateTaken > 0) {
            const auto dt = QDateTime::fromMSecsSinceEpoch(r.dateTaken);
            if (m_groupBy == "year") lbl = dt.toString("yyyy");
            else if (m_groupBy == "day") lbl = dt.toString("ddd, dd MMM yyyy");
            else lbl = dt.toString("MMMM yyyy");
        }
        int gi = gIndex.value(lbl, -1);
        if (gi < 0) {
            gi = groups.size();
            gIndex.insert(lbl, gi);
            groups.append({lbl, {}});
        }
        groups[gi].second.append(i);
    }

    int y = m_pad;
    for (const auto& g : groups) {
        m_rows.append({true, y, 32, QString("%1  (%2)").arg(g.first).arg(g.second.size()), {}});
        y += 32;
        for (int i = 0; i < g.second.size(); i += m_cols) {
            Row tr;
            tr.isHeader = false;
            tr.y = y;
            tr.h = m_cell;
            for (int c = 0; c < m_cols && (i + c) < g.second.size(); ++c) {
                tr.indices.append(g.second[i + c]);
            }
            m_rows.append(std::move(tr));
            y += m_cell + m_gap;
        }
        y += 10;
    }

    m_totalH = y + 40;
    verticalScrollBar()->setRange(0, qMax(0, m_totalH - viewport()->height()));
    verticalScrollBar()->setPageStep(viewport()->height());
    verticalScrollBar()->setSingleStep(48);
}

void PhotoGridWidget::drawConfidentialMask(QPainter& p, const QRect& r) {
    p.save();
    QPainterPath cp;
    cp.addRoundedRect(r, 6, 6);
    p.setClipPath(cp);
    p.fillRect(r, QColor("#131720"));
    p.setPen(QPen(QColor(255, 255, 255, 14), 1));
    for (int x = r.left() - r.height(); x < r.right() + 14; x += 14) {
        p.drawLine(x, r.bottom(), x + r.height(), r.top());
    }
    const int cy = r.center().y();
    QFont f = p.font();
    f.setBold(true);
    f.setPointSize(9);
    p.setFont(f);
    p.setPen(QColor("#f5b041"));
    p.drawText(QRect(r.left(), cy - 22, r.width(), 20), Qt::AlignCenter, "LOCKED");
    p.setPen(QColor("#eef1f6"));
    p.drawText(QRect(r.left(), cy - 2, r.width(), 20), Qt::AlignCenter, "CONFIDENTIAL");
    p.restore();
}

void PhotoGridWidget::paintEvent(QPaintEvent*) {
    QPainter p(viewport());
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setRenderHint(QPainter::SmoothPixmapTransform, true);
    p.fillRect(viewport()->rect(), QColor("#0f1115"));

    if (m_items.isEmpty()) {
        p.setPen(QColor("#98a2b3"));
        p.drawText(viewport()->rect(), Qt::AlignCenter, "No matching photos or videos.");
        return;
    }

    const int scrollY = verticalScrollBar()->value();
    const int visTop = scrollY - 40;
    const int visBot = scrollY + viewport()->height() + 40;

    for (const auto& row : m_rows) {
        if (row.y + row.h < visTop) continue;
        if (row.y > visBot) break;
        const int sy = row.y - scrollY;

        if (row.isHeader) {
            QFont hf = p.font();
            hf.setBold(true);
            hf.setPointSize(11);
            p.setFont(hf);
            p.setPen(QColor("#eef1f6"));
            p.drawText(QRect(m_pad, sy, viewport()->width() - m_pad * 2, row.h), Qt::AlignVCenter | Qt::AlignLeft, row.label);
            continue;
        }

        for (int col = 0; col < row.indices.size(); ++col) {
            const int idx = row.indices[col];
            const auto& rec = m_items[idx];
            const int tx = m_pad + col * (m_cell + m_gap);
            const QRect rect(tx, sy, m_cell, m_cell);
            const bool sel = m_selectedIds.contains(rec.id);

            QPainterPath path;
            path.addRoundedRect(rect, 6, 6);
            p.fillPath(path, QColor("#1f242e"));

            const QRect drawR = sel ? rect.adjusted(4, 4, -4, -4) : rect;
            if (rec.hidden) {
                drawConfidentialMask(p, drawR);
            } else {
                const QString rpath = m_roots->value(rec.rootId).path;
                const QString fullPath = rpath.isEmpty() ? QString() : (rpath + "/" + rec.relPath);
                if (auto* pm = m_cache->get(rec.id, fullPath)) {
                    p.save();
                    QPainterPath cp;
                    cp.addRoundedRect(drawR, 6, 6);
                    p.setClipPath(cp);
                    p.drawPixmap(drawR, *pm);
                    p.restore();
                } else {
                    p.setPen(QColor("#98a2b3"));
                    p.drawText(rect, Qt::AlignCenter, rec.ext.toUpper());
                }
            }

            if (sel) {
                p.setPen(QPen(QColor("#6391ff"), 2.5));
                p.setBrush(Qt::NoBrush);
                p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 6, 6);
            }
        }
    }
}

void PhotoGridWidget::resizeEvent(QResizeEvent* e) {
    QAbstractScrollArea::resizeEvent(e);
    rebuildLayout();
}

int PhotoGridWidget::hitTestTile(const QPoint& pos) const {
    const int mx = pos.x();
    const int my = pos.y() + verticalScrollBar()->value();
    for (const auto& row : m_rows) {
        if (row.isHeader) continue;
        if (my >= row.y && my < row.y + row.h) {
            const int col = (mx - m_pad) / (m_cell + m_gap);
            if (col >= 0 && col < row.indices.size()) {
                const int tx = m_pad + col * (m_cell + m_gap);
                if (mx >= tx && mx <= tx + m_cell) return row.indices[col];
            }
        }
    }
    return -1;
}

void PhotoGridWidget::mousePressEvent(QMouseEvent* e) {
    if (e->button() != Qt::LeftButton) return;
    const int idx = hitTestTile(e->pos());
    if (idx < 0) {
        clearSelection();
        return;
    }
    const QString fid = m_items[idx].id;
    if (e->modifiers() & Qt::ControlModifier) {
        if (m_selectedIds.contains(fid)) m_selectedIds.remove(fid);
        else m_selectedIds.insert(fid);
    } else {
        m_selectedIds = {fid};
    }
    viewport()->update();
    emit selectionChanged();
}

void PhotoGridWidget::mouseDoubleClickEvent(QMouseEvent* e) {
    if (e->button() == Qt::LeftButton) {
        const int idx = hitTestTile(e->pos());
        if (idx >= 0) emit openItem(idx);
    }
}

void PhotoGridWidget::wheelEvent(QWheelEvent* e) {
    if (e->modifiers() & Qt::ControlModifier) {
        setTileSize(m_tileSize + (e->angleDelta().y() > 0 ? 14 : -14));
        e->accept();
        return;
    }
    QAbstractScrollArea::wheelEvent(e);
}

} // namespace ps
