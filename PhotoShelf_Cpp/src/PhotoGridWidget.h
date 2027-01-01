#pragma once
#include "Models.h"
#include "ThumbCache.h"
#include <QAbstractScrollArea>
#include <QHash>
#include <QSet>

namespace ps {

class PhotoGridWidget : public QAbstractScrollArea {
    Q_OBJECT
public:
    PhotoGridWidget(ThumbCache* cache, const QHash<QString, RootInfo>* roots, QWidget* parent = nullptr);

    void setItems(const QVector<FileRecord>& items, const QString& groupBy = "month", bool resetScroll = true);
    void setTileSize(int px);
    void clearSelection();
    QVector<FileRecord> selectedRecords() const;
    const QVector<FileRecord>& items() const { return m_items; }

signals:
    void openItem(int index);
    void selectionChanged();

protected:
    void paintEvent(QPaintEvent* event) override;
    void resizeEvent(QResizeEvent* event) override;
    void mousePressEvent(QMouseEvent* event) override;
    void mouseDoubleClickEvent(QMouseEvent* event) override;
    void wheelEvent(QWheelEvent* event) override;

private:
    struct Row {
        bool isHeader = false;
        int y = 0;
        int h = 0;
        QString label;
        QVector<int> indices;
    };

    void rebuildLayout();
    int hitTestTile(const QPoint& pos) const;
    static void drawConfidentialMask(QPainter& p, const QRect& r);

    ThumbCache* m_cache;
    const QHash<QString, RootInfo>* m_roots;
    QVector<FileRecord> m_items;
    QSet<QString> m_selectedIds;
    QVector<Row> m_rows;
    QString m_groupBy = "month";
    int m_tileSize = 168;
    int m_cols = 4;
    int m_cell = 168;
    int m_gap = 6;
    int m_pad = 12;
    int m_totalH = 0;
};

} // namespace ps
