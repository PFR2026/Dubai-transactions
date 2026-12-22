/**
 * PalmFields - put the newest Property Finder transactions into the EXISTING Drive files, in place.
 *
 * Runs inside the palmfieldsrealty Google account, every hour. Each time it reads manifest.json from the
 * year-files branch of github.com/PFR2026/Dubai-transactions (the nightly job rebuilds the year files there).
 * For every file whose version is newer than the one it last copied, it downloads the file, checks its size and
 * SHA-256, and writes it INTO the existing Drive file of the same name in Experimentations, Integrations and
 * Master backup (same file, same file id - the CRM keeps reading the same files). A new file is made only when
 * the folder has no file of that name yet (a new year: the first 2027 transaction makes the 2027 files).
 * If a folder holds two files of the same name it touches neither and writes that in the log.
 * Log: "Nightly update log.txt" in Experimentations > Dubai Transactions (Property Finder).
 *
 * Setup, once: paste this file in a new Apps Script project (palmfieldsrealty account), Run "setup", allow access.
 */
var RAW = 'https://raw.githubusercontent.com/PFR2026/Dubai-transactions/year-files/';
var ROOTS = {
  'Experimentations': '1FpX-KDYpk6keazk6-Cmx9jgh83gW4bTP',
  'Integrations': '18IQfw-3TNVRTyEAUW7q6shv9SNeM6Zfs',
  'Master backup': '1b8eyF87VQkBuTWIt33BvcYkhuBT2wE07'
};
var LOG_ROOT = '1FpX-KDYpk6keazk6-Cmx9jgh83gW4bTP';
var BIG = 30 * 1024 * 1024;   // bigger files are moved in pieces
// 22 Dec 2026 only: put back the original 2026 sales files (moved to the trash by mistake) and remove the copies
// that replaced them, so the original files are the ones that get updated.
var FIX_22DEC = {
  restore: ['1V2ucs5wIkWVRImusYbfR8ytGdPP-r9eG', '1-mkJQY2KDBkfssgjR-v7N2KDyk1T4o41', '1k9cVt7x3y0q7_-MM6DtTlBt7TXjL8dfY',
            '11b8Px_JyvFeAnXAHukJpLT91rTftdVx1', '1lnPd5lZJQBiFl6_7CUCt5a5a6lMDKxen', '1MPTsxpE8dwUJo9dG6c3e5scAd8RahMJB'],
  remove: ['1M4rqtytqkUDVq4z8wFb-smmGa5859pXF', '1Rce1iu8egBWRLKs5S3ArsNJbYvBWuYoC', '1OSmSdxgWZJYwttNjWcZMpRpnvZm3edLl',
           '18jENzYGMwnJMWaoYDwf5V6ZGLVj1EHxq', '167axxew37L_OSi3hsI8ycVRLmn33KU3K', '1wDjRlzpQgc63ESuMzUJi29UI9rIqHjcc']
};

function setup() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'runUpdate') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('runUpdate').timeBased().everyHours(1).create();
  runUpdate();
}

function runUpdate() {
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(1000)) return;
  var props = PropertiesService.getScriptProperties();
  var lines = [];
  try {
    if (!props.getProperty('fix_22dec')) {
      FIX_22DEC.restore.forEach(function (id) { DriveApp.getFileById(id).setTrashed(false); });
      FIX_22DEC.remove.forEach(function (id) { DriveApp.getFileById(id).setTrashed(true); });
      props.setProperty('fix_22dec', 'done');
      lines.push('Put back the 6 original 2026 sales files and removed the 6 copies made on 22 Dec.');
    }
    var res = UrlFetchApp.fetch(RAW + 'manifest.json?t=' + Date.now(), {muteHttpExceptions: true});
    if (res.getResponseCode() !== 200) throw new Error('manifest: HTTP ' + res.getResponseCode());
    var files = JSON.parse(res.getContentText()).files || {};
    Object.keys(files).forEach(function (path) {
      var info = files[path];
      var key = 'v:' + path;
      if (!(info.version > 0) || String(info.version) === props.getProperty(key)) return;
      var url = RAW + path.split('/').map(encodeURIComponent).join('/');
      var parts = path.split('/'), name = parts.pop(), ok = true;
      var targets = [];
      Object.keys(ROOTS).forEach(function (label) {
        try { targets.push({label: label, folder: folderAt(ROOTS[label], parts), file: oneFile(folderAt(ROOTS[label], parts), name)}); }
        catch (e) { ok = false; lines.push('FAILED ' + label + ' ' + path + ': ' + e.message); }
      });
      if (info.size <= BIG) {
        var r = UrlFetchApp.fetch(url, {muteHttpExceptions: true});
        if (r.getResponseCode() !== 200) { lines.push('SKIPPED ' + path + ': download HTTP ' + r.getResponseCode()); return; }
        var bytes = r.getContent();
        if (bytes.length !== info.size || sha256(bytes) !== info.sha256) {
          lines.push('SKIPPED ' + path + ': download does not match the manifest yet (tried again next hour)'); return;
        }
        targets.forEach(function (t) {
          try {
            if (!t.file) {
              t.folder.createFile(Utilities.newBlob(bytes, 'application/vnd.apache.parquet', name));
              lines.push(t.label + ': made the new file ' + path); return;
            }
            var up = UrlFetchApp.fetch('https://www.googleapis.com/upload/drive/v3/files/' + t.file.getId() +
                                       '?uploadType=media&supportsAllDrives=true', {
              method: 'patch', contentType: 'application/vnd.apache.parquet', payload: bytes,
              headers: {Authorization: 'Bearer ' + ScriptApp.getOAuthToken()}, muteHttpExceptions: true});
            if (up.getResponseCode() !== 200) throw new Error('Drive HTTP ' + up.getResponseCode() + ' ' + up.getContentText().slice(0, 200));
            lines.push(t.label + ': updated ' + path + ' in place (' + info.rows + ' rows, newest ' + info.newest + ')');
          } catch (e) { ok = false; lines.push('FAILED ' + t.label + ' ' + path + ': ' + e.message); }
        });
      } else {
        // A big file (Bulk deals Rentals is about 50 MB, over one fetch): moved in pieces, each piece checked
        // against the manifest, into each existing file through one resumable upload per folder.
        if (!info.chunks) { lines.push('SKIPPED ' + path + ': no pieces listed'); return; }
        var live = [];
        targets.forEach(function (t) {
          if (!t.file) { ok = false; lines.push('FAILED ' + t.label + ' ' + path + ': no existing file (a big new file is not made)'); return; }
          var s = UrlFetchApp.fetch('https://www.googleapis.com/upload/drive/v3/files/' + t.file.getId() +
                                    '?uploadType=resumable&supportsAllDrives=true', {
            method: 'patch', contentType: 'application/json; charset=UTF-8', payload: '{}', muteHttpExceptions: true,
            headers: {Authorization: 'Bearer ' + ScriptApp.getOAuthToken(), 'X-Upload-Content-Type': 'application/vnd.apache.parquet',
                      'X-Upload-Content-Length': String(info.size)}});
          var loc = s.getHeaders()['Location'] || s.getHeaders()['location'];
          if (s.getResponseCode() !== 200 || !loc) { ok = false; lines.push('FAILED ' + t.label + ' ' + path + ': upload start HTTP ' + s.getResponseCode()); return; }
          live.push({t: t, loc: loc});
        });
        for (var c = 0; c < info.chunks.length && live.length; c++) {
          var ch = info.chunks[c], end = ch.start + ch.len - 1;
          var g = UrlFetchApp.fetch(url, {headers: {Range: 'bytes=' + ch.start + '-' + end}, muteHttpExceptions: true});
          var piece = g.getContent();
          if ((g.getResponseCode() !== 206 && g.getResponseCode() !== 200) || piece.length !== ch.len || sha256(piece) !== ch.sha256) {
            ok = false; lines.push('SKIPPED ' + path + ': piece ' + (c + 1) + ' does not match the manifest yet (the Drive files keep their old content; tried again next hour)');
            live = []; break;       // an unfinished resumable upload changes nothing in Drive
          }
          live = live.filter(function (u) {
            var p = UrlFetchApp.fetch(u.loc, {method: 'put', payload: piece, contentType: 'application/vnd.apache.parquet',
              headers: {'Content-Range': 'bytes ' + ch.start + '-' + end + '/' + info.size}, muteHttpExceptions: true, followRedirects: false});
            var code = p.getResponseCode(), last = c === info.chunks.length - 1;
            if ((last && (code === 200 || code === 201)) || (!last && code === 308)) {
              if (last) lines.push(u.t.label + ': updated ' + path + ' in place (' + info.rows + ' rows, newest ' + info.newest + ')');
              return true;
            }
            ok = false; lines.push('FAILED ' + u.t.label + ' ' + path + ': piece ' + (c + 1) + ' HTTP ' + code); return false;
          });
        }
      }
      if (ok) props.setProperty(key, String(info.version));   // a failed folder is tried again next hour
    });
  } catch (e) {
    lines.push('FAILED: ' + e.message);
  } finally {
    if (lines.length) writeLog(lines);
    lock.releaseLock();
  }
}

function folderAt(rootId, parts) {
  var folder = DriveApp.getFolderById(rootId);
  for (var i = 0; i < parts.length; i++) {
    var it = folder.getFoldersByName(parts[i]);
    if (!it.hasNext()) throw new Error('no folder ' + parts.slice(0, i + 1).join(' > '));
    folder = it.next();
  }
  return folder;
}

function oneFile(folder, name) {
  var found = [], fi = folder.getFilesByName(name);
  while (fi.hasNext()) { var f = fi.next(); if (!f.isTrashed()) found.push(f); }
  if (found.length > 1) throw new Error(found.length + ' files named ' + name + ' - left both as they are');
  return found[0] || null;
}

function sha256(bytes) {
  return Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, bytes).map(function (b) {
    return ('0' + (b & 0xff).toString(16)).slice(-2);
  }).join('');
}

function writeLog(lines) {
  var stamp = Utilities.formatDate(new Date(), 'Asia/Dubai', 'yyyy-MM-dd HH:mm');
  var text = lines.map(function (l) { return stamp + '  ' + l; }).join('\n') + '\n';
  var folder = DriveApp.getFolderById(LOG_ROOT), it = folder.getFilesByName('Nightly update log.txt');
  if (it.hasNext()) { var f = it.next(); f.setContent((text + f.getBlob().getDataAsString()).slice(0, 200000)); }
  else folder.createFile('Nightly update log.txt', text, 'text/plain');
  Logger.log(text);
}
