// Offline submission queue for the worker completion page.
//
// Field workers frequently have no reception on-site. Instead of losing their
// work, a submission (form data + captured photos) is persisted to IndexedDB and
// automatically retried when connectivity returns. IndexedDB stores Blobs
// natively, so photos survive a page reload / app close.

export type QueuedPhoto = {
  workOrderItemId: number;
  blob: Blob;
  name: string;
  type: string;
  gps?: { lat: number; lon: number; acc?: number } | null;
};

export type QueuedSubmission = {
  id: string;
  token: string;
  woTitle: string;
  // Submission payload; items[].evidence_photo_ids are filled in at sync time
  // once the queued photos have been uploaded and assigned server ids.
  payload: any;
  photos: QueuedPhoto[];
  createdAt: number;
};

const DB_NAME = "agavefield-offline";
const STORE = "submissions";
const DB_VERSION = 1;

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE)) {
        db.createObjectStore(STORE, { keyPath: "id" });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

function tx<T>(mode: IDBTransactionMode, fn: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  return openDb().then(
    (db) =>
      new Promise<T>((resolve, reject) => {
        const t = db.transaction(STORE, mode);
        const req = fn(t.objectStore(STORE));
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
        t.oncomplete = () => db.close();
      }),
  );
}

export async function enqueueSubmission(item: QueuedSubmission): Promise<void> {
  await tx("readwrite", (s) => s.put(item));
}

export async function listQueued(): Promise<QueuedSubmission[]> {
  const all = await tx<QueuedSubmission[]>("readonly", (s) => s.getAll() as IDBRequest<QueuedSubmission[]>);
  return (all || []).sort((a, b) => a.createdAt - b.createdAt);
}

export async function removeQueued(id: string): Promise<void> {
  await tx("readwrite", (s) => s.delete(id));
}

export async function countQueued(): Promise<number> {
  try {
    return (await listQueued()).length;
  } catch {
    return 0;
  }
}

export function isSupported(): boolean {
  return typeof indexedDB !== "undefined";
}
