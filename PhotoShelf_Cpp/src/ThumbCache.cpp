#include "ThumbCache.h"
#include "Database.h"
#include <QFile>
#include <QImageReader>
#include <QRunnable>

namespace ps {

class ThumbWorker : public QRunnable {
public:
    ThumbWorker(QString fileId, QString fullPath, QString thumbPath, QObject* receiver)
        : m_fileId(std::move(fileId)), m_fullPath(std::move(fullPath))
        , m_thumbPath(std::move(thumbPath)), m_receiver(receiver) {}

    void run() override {
        QString src = QFile::exists(m_thumbPath) ? m_thumbPath : m_fullPath;
        if (src.isEmpty() || !QFile::exists(src)) return;

        QImageReader reader(src);
        reader.setAutoTransform(true);
        const QSize sz = reader.size();
        if (sz.isValid() && (sz.width() > 360 || sz.height() > 360)) {
            reader.setScaledSize(sz.scaled(320, 320, Qt::KeepAspectRatio));
        }
        QImage img = reader.read();
        if (img.isNull()) return;

        if (!QFile::exists(m_thumbPath)) {
            img.save(m_thumbPath, "JPEG", 82);
        }
        const int side = qMin(img.width(), img.height());
        if (side > 0 && img.width() != img.height()) {
            img = img.copy((img.width() - side) / 2, (img.height() - side) / 2, side, side);
        }
        if (img.width() > 260) {
            img = img.scaled(260, 260, Qt::KeepAspectRatio, Qt::SmoothTransformation);
        }
        QMetaObject::invokeMethod(m_receiver, "onLoaded", Qt::QueuedConnection,
                                  Q_ARG(QString, m_fileId), Q_ARG(QImage, img));
    }

private:
    QString m_fileId;
    QString m_fullPath;
    QString m_thumbPath;
    QObject* m_receiver;
};

ThumbCache::ThumbCache(const QString& thumbDir, int maxItems, QObject* parent)
    : QObject(parent), m_thumbDir(thumbDir), m_cache(maxItems)
{
    m_pool.setMaxThreadCount(4);
}

QPixmap* ThumbCache::get(const QString& fileId, const QString& fullPath) {
    if (auto* pm = m_cache.object(fileId)) return pm;
    if (!m_pending.contains(fileId)) {
        if (m_pending.size() > 120) {
            m_pool.clear();
            m_pending.clear();
        }
        m_pending.insert(fileId);
        const QString tpath = Database::thumbPathFor(m_thumbDir, fileId);
        m_pool.start(new ThumbWorker(fileId, fullPath, tpath, this));
    }
    return nullptr;
}

void ThumbCache::clearPending() {
    m_pool.clear();
    m_pending.clear();
}

void ThumbCache::onLoaded(const QString& fileId, const QImage& img) {
    m_pending.remove(fileId);
    if (img.isNull()) return;
    m_cache.insert(fileId, new QPixmap(QPixmap::fromImage(img)));
    emit ready(fileId);
}

} // namespace ps
