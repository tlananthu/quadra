#pragma once
#include <QCache>
#include <QImage>
#include <QObject>
#include <QPixmap>
#include <QSet>
#include <QThreadPool>

namespace ps {

class ThumbCache : public QObject {
    Q_OBJECT
public:
    explicit ThumbCache(const QString& thumbDir, int maxItems = 1500, QObject* parent = nullptr);
    QPixmap* get(const QString& fileId, const QString& fullPath);
    void clearPending();

signals:
    void ready(const QString& fileId);

private slots:
    void onLoaded(const QString& fileId, const QImage& img);

private:
    QString m_thumbDir;
    QCache<QString, QPixmap> m_cache;
    QSet<QString> m_pending;
    QThreadPool m_pool;
};

} // namespace ps
