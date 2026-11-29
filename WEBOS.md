# Cap Table on WebOS

This checkout comes from src/cap-table and the MIT license in HeyPuter/everything at 4942b165249ac1bec4109063cee242824877309e. Run npm ci, npm test -- --maxWorkers=2 --testTimeout=30000, and npm run build. Keep the dependency lock and public/legal notices with the application.

Each .captable file holds one company's versioned upstream backup, native transaction journal, ownership records and referenced attachment bytes. The hosted store uses memory for its journal and documents. WebOS Files owns the saved revision. webos/index.mjs mounts the Desktop document host. webos/editor.js prepares an isolated native workspace before swapping to a new document, using the host's mountJsonProject and projectAttachments APIs. The backup is checked with the upstream importer and its equity records must match the loaded journal. WebOS supplies the account identity. The app's reports, grant calculations and certificates remain owned by Cap Table. Live financing, investor invitations and payment services are separate candidates. Accounting overlaps financial reporting.

The native document loads the viewer’s project-frame-storage.js before its modules. The host mountFramedJsonProject gives that document private in-memory Web Storage and disables native IndexedDB.

## Physical phone replay

1. Open Cap Table from Office, add two test stakeholders, then issue common shares to one of them. Open Cap table and check the outstanding shares and ownership.
2. Save to My files as a .captable document. Sign in afresh, reopen it from Files and check the holders, share quantity and ownership. Edit a holder, save and reopen.
3. With a pending edit try Save as at an occupied name and check both the edit and existing file survive.
4. In Anon add a test stakeholder, save the temporary document and reopen it. Confirm that a fresh guest session has separate My files.
