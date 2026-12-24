const {defineConfig}=require('@playwright/test');
module.exports=defineConfig({
 testDir:'./tests',workers:1,use:{baseURL:'http://127.0.0.1:3100',browserName:'chromium'},
 webServer:{command:'npm run dev -- --hostname 127.0.0.1 --port 3100',url:'http://127.0.0.1:3100/paper',reuseExistingServer:false,timeout:120000}
});
