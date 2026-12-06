#!/usr/bin/env node
'use strict';
// v2 compatibility: `node src/app.js` still starts the server (the entry point is src/index.js since v3).
if (require.main === module) require('./index').main();
module.exports = require('./server');
