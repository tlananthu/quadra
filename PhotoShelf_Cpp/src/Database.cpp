#include "Database.h"
#include <QCryptographicHash>
#include <QDateTime>
#include <QDir>
#include <QDirIterator>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QSqlError>
#include <QSqlQuery>
#include <QVariant>

namespace ps {

static const QSet<QString> kImageExts = {"jpg","jpeg","png","webp","gif","bmp","avif","heic","heif","tif","tiff"};
static const QSet<QString> kVideoExts = {"mp4","mov","m4v","webm","mkv","avi","3gp","mts","m2ts"};
static const QSet<QString> kPdfExts   = {"pdf"};

Database::Database(const QString& dataDir)
    : m_dataDir(QDir::cleanPath(dataDir))
    , m_dbPath(m_dataDir + "/photoshelf.db")
    , m_thumbDir(m_dataDir + "/thumbs")
    , m_faceDir(m_dataDir + "/faces")
    , m_connName("photoshelf_main")
{
    QDir().mkpath(m_dataDir);
    QDir().mkpath(m_thumbDir);
    QDir().mkpath(m_faceDir);
}

Database::~Database() {
    if (m_db.isOpen()) m_db.close();
}

bool Database::open() {
    if (QSqlDatabase::contains(m_connName)) {
        m_db = QSqlDatabase::database(m_connName);
    } else {
        m_db = QSqlDatabase::addDatabase("QSQLITE", m_connName);
        m_db.setDatabaseName(m_dbPath);
    }
    if (!m_db.open()) return false;

    QSqlQuery q(m_db);
    q.exec("PRAGMA journal_mode=WAL;");
    q.exec("PRAGMA synchronous=NORMAL;");
    q.exec("PRAGMA cache_size=-65536;");
    q.exec("PRAGMA temp_store=MEMORY;");
    ensureSchema();
    return true;
}

void Database::ensureSchema() {
    QSqlQuery q(m_db);
    q.exec("CREATE TABLE IF NOT EXISTS roots (rootId TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL UNIQUE, addedAt INTEGER, lastScannedAt INTEGER, selectedSubfolders TEXT DEFAULT NULL)");
    q.exec("CREATE TABLE IF NOT EXISTS files (id TEXT PRIMARY KEY, rootId TEXT NOT NULL, relPath TEXT NOT NULL, name TEXT NOT NULL, folder TEXT NOT NULL, ext TEXT NOT NULL, type TEXT NOT NULL, size INTEGER, lastModified INTEGER, dateTaken INTEGER, camera TEXT, width INTEGER DEFAULT 0, height INTEGER DEFAULT 0, trashed INTEGER DEFAULT 0, trashPath TEXT, fav INTEGER DEFAULT 0, tags TEXT DEFAULT '[]', albums TEXT DEFAULT '[]', notes TEXT DEFAULT '', dateSource TEXT DEFAULT 'mtime', sha256 TEXT, lat REAL, lon REAL, placeCity TEXT DEFAULT '', placeState TEXT DEFAULT '', placeCountry TEXT DEFAULT '', faceScanned INTEGER DEFAULT 0, thingsScanned INTEGER DEFAULT 0, docScanned INTEGER DEFAULT 0, ocrText TEXT DEFAULT '', ocrScanned INTEGER DEFAULT 0, editRecipe TEXT DEFAULT '{}', mmdd INTEGER DEFAULT 0, yr INTEGER DEFAULT 0)");
    q.exec("CREATE TABLE IF NOT EXISTS albums (albumId TEXT PRIMARY KEY, name TEXT NOT NULL, createdAt INTEGER)");
    q.exec("CREATE TABLE IF NOT EXISTS people (personId TEXT PRIMARY KEY, name TEXT NOT NULL, coverFaceId TEXT, categories TEXT DEFAULT '[]', dob TEXT DEFAULT '', ignored INTEGER DEFAULT 0, createdAt INTEGER)");
    q.exec("CREATE TABLE IF NOT EXISTS faces (faceId TEXT PRIMARY KEY, fileId TEXT NOT NULL, personId TEXT, embedding TEXT, thumbPath TEXT, score REAL DEFAULT 0.5, ignored INTEGER DEFAULT 0, confirmed INTEGER DEFAULT 1, rejectedPids TEXT DEFAULT '[]', bbox TEXT DEFAULT '', createdAt INTEGER)");
    q.exec("CREATE TABLE IF NOT EXISTS file_albums (fileId TEXT NOT NULL, albumId TEXT NOT NULL, PRIMARY KEY (fileId, albumId))");
    q.exec("CREATE TABLE IF NOT EXISTS file_tags (fileId TEXT NOT NULL, tag TEXT NOT NULL, PRIMARY KEY (fileId, tag))");
    q.exec("CREATE INDEX IF NOT EXISTS idx_files_trashed_date ON files(trashed, dateTaken DESC)");
    q.exec("CREATE INDEX IF NOT EXISTS idx_fa_album ON file_albums(albumId)");
    q.exec("CREATE INDEX IF NOT EXISTS idx_ft_tag ON file_tags(tag)");
}

QStringList Database::parseJsonStringList(const QString& raw) {
    if (raw.isEmpty() || raw == "[]") return {};
    const auto doc = QJsonDocument::fromJson(raw.toUtf8());
    if (!doc.isArray()) return {};
    QStringList out;
    for (const auto& v : doc.array()) {
        if (v.isString()) out.append(v.toString());
    }
    return out;
}

QHash<QString, RootInfo> Database::loadRoots() {
    QHash<QString, RootInfo> out;
    QSqlQuery q(m_db);
    if (q.exec("SELECT rootId, name, path FROM roots ORDER BY addedAt ASC")) {
        while (q.next()) {
            RootInfo r;
            r.rootId = q.value(0).toString();
            r.name = q.value(1).toString();
            r.path = q.value(2).toString();
            r.connected = QDir(r.path).exists();
            out.insert(r.rootId, r);
        }
    }
    return out;
}

LibraryCounts Database::loadCounts() {
    LibraryCounts c;
    auto scalar = [&](const QString& sql) -> int {
        QSqlQuery q(m_db);
        return (q.exec(sql) && q.next()) ? q.value(0).toInt() : 0;
    };
    c.active    = scalar("SELECT COUNT(*) FROM files WHERE trashed = 0");
    c.trashed   = scalar("SELECT COUNT(*) FROM files WHERE trashed = 1");
    c.fav       = scalar("SELECT COUNT(*) FROM files WHERE trashed = 0 AND fav = 1");
    c.documents = scalar("SELECT COUNT(DISTINCT ft.fileId) FROM file_tags ft JOIN files f ON f.id = ft.fileId AND f.trashed = 0 WHERE ft.tag IN ('document','id_document','screenshot','pdf')");
    c.places    = scalar("SELECT COUNT(DISTINCT placeCity) FROM files WHERE trashed = 0 AND placeCity != ''");
    c.people    = scalar("SELECT COUNT(*) FROM people WHERE ignored = 0");
    c.albums    = scalar("SELECT COUNT(*) FROM albums");
    c.tags      = scalar("SELECT COUNT(DISTINCT tag) FROM file_tags");
    return c;
}

QVector<FileRecord> Database::queryFiles(const QString& whereClause, const QVariantList& params, int limit) {
    QVector<FileRecord> out;
    QString sql = "SELECT id, rootId, relPath, name, folder, ext, type, size, dateTaken, camera, width, height, trashed, fav, tags, albums, notes, placeCity, placeState, placeCountry, yr, mmdd FROM files";
    if (!whereClause.isEmpty()) sql += " WHERE " + whereClause;
    sql += " ORDER BY dateTaken DESC";
    if (limit > 0) sql += QString(" LIMIT %1").arg(limit);

    QSqlQuery q(m_db);
    q.prepare(sql);
    for (const auto& p : params) q.addBindValue(p);
    if (!q.exec()) return out;

    while (q.next()) {
        FileRecord r;
        r.id = q.value(0).toString();
        r.rootId = q.value(1).toString();
        r.relPath = q.value(2).toString();
        r.name = q.value(3).toString();
        r.folder = q.value(4).toString();
        r.ext = q.value(5).toString();
        r.type = q.value(6).toString();
        r.size = q.value(7).toLongLong();
        r.dateTaken = q.value(8).toLongLong();
        r.camera = q.value(9).toString();
        r.width = q.value(10).toInt();
        r.height = q.value(11).toInt();
        r.trashed = q.value(12).toInt() != 0;
        r.fav = q.value(13).toInt() != 0;
        r.tags = parseJsonStringList(q.value(14).toString());
        r.albums = parseJsonStringList(q.value(15).toString());
        r.hidden = r.albums.contains(HIDDEN_ALBUM_ID);
        r.notes = q.value(16).toString();
        r.placeCity = q.value(17).toString();
        r.placeState = q.value(18).toString();
        r.placeCountry = q.value(19).toString();
        r.yr = q.value(20).toInt();
        r.mmdd = q.value(21).toInt();
        out.append(std::move(r));
    }
    return out;
}

QVector<AlbumInfo> Database::loadAlbums() {
    QVector<AlbumInfo> out;
    QSqlQuery q(m_db);
    if (q.exec("SELECT a.albumId, a.name, COUNT(fa.fileId) FROM albums a LEFT JOIN file_albums fa ON fa.albumId = a.albumId GROUP BY a.albumId ORDER BY a.name ASC")) {
        while (q.next()) {
            out.append({q.value(0).toString(), q.value(1).toString(), q.value(2).toInt()});
        }
    }
    return out;
}

QVector<PersonInfo> Database::loadPeople(bool ignored) {
    QVector<PersonInfo> out;
    QSqlQuery q(m_db);
    q.prepare("SELECT p.personId, p.name, COALESCE(p.coverFaceId,''), p.ignored, COUNT(f.faceId) FROM people p LEFT JOIN faces f ON f.personId = p.personId AND f.ignored = ? WHERE p.ignored = ? GROUP BY p.personId ORDER BY COUNT(f.faceId) DESC");
    q.addBindValue(ignored ? 1 : 0);
    q.addBindValue(ignored ? 1 : 0);
    if (q.exec()) {
        while (q.next()) {
            out.append({q.value(0).toString(), q.value(1).toString(), q.value(2).toString(), q.value(3).toInt() != 0, q.value(4).toInt()});
        }
    }
    return out;
}

QVector<QPair<QString, int>> Database::loadTags() {
    QVector<QPair<QString, int>> out;
    QSqlQuery q(m_db);
    if (q.exec("SELECT ft.tag, COUNT(*) FROM file_tags ft JOIN files f ON f.id = ft.fileId AND f.trashed = 0 GROUP BY ft.tag ORDER BY COUNT(*) DESC, ft.tag ASC")) {
        while (q.next()) out.append({q.value(0).toString(), q.value(1).toInt()});
    }
    return out;
}

bool Database::toggleFavourite(const QStringList& fileIds, bool fav) {
    m_db.transaction();
    QSqlQuery q(m_db);
    q.prepare("UPDATE files SET fav = ? WHERE id = ?");
    for (const auto& id : fileIds) {
        q.addBindValue(fav ? 1 : 0);
        q.addBindValue(id);
        q.exec();
    }
    return m_db.commit();
}

bool Database::setHidden(const QStringList& fileIds, bool hide) {
    m_db.transaction();
    if (hide) {
        QSqlQuery qa(m_db);
        qa.prepare("INSERT OR IGNORE INTO albums (albumId, name, createdAt) VALUES (?, 'Hidden', ?)");
        qa.addBindValue(HIDDEN_ALBUM_ID);
        qa.addBindValue(QDateTime::currentMSecsSinceEpoch());
        qa.exec();
    }
    for (const auto& id : fileIds) {
        QSqlQuery qs(m_db);
        qs.prepare("SELECT albums FROM files WHERE id = ?");
        qs.addBindValue(id);
        if (!qs.exec() || !qs.next()) continue;
        QStringList albs = parseJsonStringList(qs.value(0).toString());
        if (hide) {
            if (!albs.contains(HIDDEN_ALBUM_ID)) albs.append(HIDDEN_ALBUM_ID);
            QSqlQuery qi(m_db);
            qi.prepare("INSERT OR IGNORE INTO file_albums (fileId, albumId) VALUES (?, ?)");
            qi.addBindValue(id);
            qi.addBindValue(HIDDEN_ALBUM_ID);
            qi.exec();
        } else {
            albs.removeAll(HIDDEN_ALBUM_ID);
            QSqlQuery qd(m_db);
            qd.prepare("DELETE FROM file_albums WHERE fileId = ? AND albumId = ?");
            qd.addBindValue(id);
            qd.addBindValue(HIDDEN_ALBUM_ID);
            qd.exec();
        }
        QJsonArray arr;
        for (const auto& a : albs) arr.append(a);
        QSqlQuery qu(m_db);
        qu.prepare("UPDATE files SET albums = ? WHERE id = ?");
        qu.addBindValue(QString::fromUtf8(QJsonDocument(arr).toJson(QJsonDocument::Compact)));
        qu.addBindValue(id);
        qu.exec();
    }
    return m_db.commit();
}

bool Database::moveToTrash(const QStringList& fileIds) {
    m_db.transaction();
    QSqlQuery q(m_db);
    q.prepare("UPDATE files SET trashed = 1 WHERE id = ?");
    for (const auto& id : fileIds) {
        q.addBindValue(id);
        q.exec();
    }
    return m_db.commit();
}

bool Database::addRoot(const QString& path) {
    QFileInfo fi(path);
    if (!fi.exists() || !fi.isDir()) return false;
    QString norm = QDir::toNativeSeparators(fi.canonicalFilePath());
    QString rid = "root_" + QString::fromLatin1(QCryptographicHash::hash(norm.toUtf8(), QCryptographicHash::Md5).toHex().left(10));
    QSqlQuery q(m_db);
    q.prepare("INSERT OR IGNORE INTO roots (rootId, name, path, addedAt) VALUES (?, ?, ?, ?)");
    q.addBindValue(rid);
    q.addBindValue(fi.fileName().isEmpty() ? norm : fi.fileName());
    q.addBindValue(norm);
    q.addBindValue(QDateTime::currentMSecsSinceEpoch());
    return q.exec();
}

int Database::scanRoot(const QString& rootId) {
    auto roots = loadRoots();
    if (!roots.contains(rootId)) return 0;
    const QString rootPath = roots[rootId].path;
    if (!QDir(rootPath).exists()) return 0;

    int added = 0;
    m_db.transaction();
    QSqlQuery ins(m_db);
    ins.prepare(
        "INSERT OR IGNORE INTO files "
        "(id, rootId, relPath, name, folder, ext, type, size, lastModified, dateTaken, trashed, mmdd, yr) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)"
    );

    QDir rootDir(rootPath);
    QDirIterator it(rootPath, QDir::Files | QDir::NoDotAndDotDot, QDirIterator::Subdirectories);
    while (it.hasNext()) {
        const QString fullPath = it.next();
        QFileInfo fi(fullPath);
        const QString ext = fi.suffix().toLower();
        QString type;
        if (kImageExts.contains(ext)) type = "image";
        else if (kVideoExts.contains(ext)) type = "video";
        else if (kPdfExts.contains(ext)) type = "pdf";
        else continue;

        const QString rel = rootDir.relativeFilePath(fullPath);
        if (rel.startsWith("_Trash/", Qt::CaseInsensitive)) continue;
        const QString fid = rootId + "::" + rel;
        const QDateTime dt = fi.lastModified();
        const qint64 ms = dt.toMSecsSinceEpoch();
        const int yr = dt.date().year();
        const int mmdd = dt.date().month() * 100 + dt.date().day();

        ins.addBindValue(fid);
        ins.addBindValue(rootId);
        ins.addBindValue(rel);
        ins.addBindValue(fi.fileName());
        ins.addBindValue(QFileInfo(rel).path());
        ins.addBindValue(ext);
        ins.addBindValue(type);
        ins.addBindValue(fi.size());
        ins.addBindValue(ms);
        ins.addBindValue(ms);
        ins.addBindValue(mmdd);
        ins.addBindValue(yr);
        if (ins.exec() && ins.numRowsAffected() > 0) ++added;
    }
    m_db.commit();
    return added;
}

QString Database::thumbPathFor(const QString& thumbDir, const QString& fileId) {
    const QString h = QString::fromLatin1(QCryptographicHash::hash(fileId.toUtf8(), QCryptographicHash::Md5).toHex());
    return thumbDir + "/" + h + ".jpg";
}

} // namespace ps
