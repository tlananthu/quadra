#pragma once
#include "Models.h"
#include <QHash>
#include <QObject>
#include <QSqlDatabase>

namespace ps {

class Database {
public:
    explicit Database(const QString& dataDir);
    ~Database();

    bool open();
    QString dataDir() const { return m_dataDir; }
    QString dbPath() const { return m_dbPath; }
    QString thumbDir() const { return m_thumbDir; }
    QString faceDir() const { return m_faceDir; }

    QHash<QString, RootInfo> loadRoots();
    LibraryCounts loadCounts();
    QVector<FileRecord> queryFiles(const QString& whereClause, const QVariantList& params = {}, int limit = 0);
    QVector<AlbumInfo> loadAlbums();
    QVector<PersonInfo> loadPeople(bool ignored = false);
    QVector<QPair<QString, int>> loadTags();

    bool toggleFavourite(const QStringList& fileIds, bool fav);
    bool setHidden(const QStringList& fileIds, bool hide);
    bool moveToTrash(const QStringList& fileIds);
    bool addRoot(const QString& path);
    int scanRoot(const QString& rootId);

    static QString thumbPathFor(const QString& thumbDir, const QString& fileId);

private:
    QString m_dataDir;
    QString m_dbPath;
    QString m_thumbDir;
    QString m_faceDir;
    QString m_connName;
    QSqlDatabase m_db;

    void ensureSchema();
    static QStringList parseJsonStringList(const QString& raw);
};

} // namespace ps
