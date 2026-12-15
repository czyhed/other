> 此公开副本使用占位地址和凭据。实际连接参数通过公司授权渠道获取。

公司内部有一个nas，如何将nas 和ai工作台进行打通，也就是想要把一些mcp和插件放到nas上面，然后员工端的ai工作台可以指定下载。是通过怎么样的方式呢？

本地的NAS的web端 url：[https://nas.example.invalid:5001/](https://nas.example.invalid:5001/)

  
账号：NAS_USER，密码：NAS_PASSWORD  
import io  
import requests  
import urllib3  
class SynologyFileStation:  
 def **init**(self, ip, port=5000, user="", pwd="", use\_https=False):  
 proto = "https" if use\_https else "http"  
 self.base = f"{proto}://{ip}:{port}/webapi/entry.cgi"  
 self.s = requests.Session()  
 if use\_https:  
 self.s.verify = False # 群晖默认自签证书  
 urllib3.disable\_warnings(urllib3.exceptions.InsecureRequestWarning)  
 self.sid = self.\_login(user, pwd)  

 def *login(self, user, pwd):*  
 *r = self.s.get(self.base, params={*  
 *"api": "SYNO.API.Auth", "version": "6", "method": "login",*  
 *"account": user, "passwd": pwd,*  
 *"session": "FileStation", "format": "sid",*  
 *})*  
 *# 响应不是 JSON 时，打印原始内容定位问题*  
 *try:*  
 *data = r.json()*  
 *except ValueError:*  
 *raise Exception(*  
 *f"响应不是 JSON（status={r.status*code}）: {r.text[:200]!r}\\n"  
 f"检查: 端口/协议是否匹配（5000=http, 5001=https）"  
 )  
 if not data.get("success"):  
 raise Exception(f"登录失败: {data}") # 400=账号密码错 406=需要2FA  
 return data["data"]["sid"]  

 def *get(self, \*\*kw):*  
 \*kw["\*sid"] = self.sid  
 r = self.s.get(self.base, params=kw)  
 try:  
 data = r.json()  
 except ValueError:  
 raise Exception(f"响应不是 JSON（status={r.status_code}）: {r.text[:200]!r}")  
 if not data.get("success"):  
 raise Exception(f"{kw.get('api')} 调用失败: {data}")  
 return data.get("data", {})  

# ---------- 读：列出所有共享文件夹（根目录） ----------

 def list_shares(self):  
 data = self.\_get(  
 api="SYNO.FileStation.List", version="2", method="list_share",  
 additional="size,time",  
 )  
 return [f["path"] for f in data.get("files", [])]  

# ---------- 读：列表 ----------

 def list_dir(self, folder_path):  
 data = self.\_get(  
 api="SYNO.FileStation.List", version="2", method="list",  
 folder_path=folder_path, additional="size,time",  
 )  
 return data.get("files", [])  

# ---------- 读：下载文件 ----------

 def download(self, nas_path, local_path):  
 r = self.s.get(self.base, params={  
 "api": "[SYNO.FileStation.Download](http://SYNO.FileStation.Download)", "version": "2",  
 "method": "download", "path": nas_path,  
 "mode": "download", "\_sid": self.sid,  
 })  
 r.raise_for_status()  
 with open(local_path, "wb") as f:  
 f.write(r.content)  

# ---------- 写：上传文件 ----------

 def upload(self, local_path, nas_dir, overwrite=True):  
 with open(local_path, "rb") as f:  
 files = {"file": f}  
 data = {  
 "api": "SYNO.FileStation.Upload", "version": "2",  
 "method": "upload", "path": nas_dir,  
 "overwrite": str(overwrite).lower(), "\_sid": self.sid,  
 }  
 r = [self.s.post](http://self.s.post)(self.base, data=data, files=files)  
 result = r.json()  
 if not result.get("success"):  
 raise Exception(f"上传失败: {result}")  

# ---------- 写：直接写文本内容 ----------

 def write_text(self, text, nas_dir, filename, overwrite=True):  
 files = {"file": (filename, io.BytesIO(text.encode("utf-8")))}  
 data = {  
 "api": "SYNO.FileStation.Upload", "version": "2",  
 "method": "upload", "path": nas_dir,  
 "overwrite": str(overwrite).lower(), "\_sid": self.sid,  
 }  
 result = [self.s.post](http://self.s.post)(self.base, data=data, files=files).json()  
 if not result.get("success"):  
 raise Exception(f"写入失败: {result}")  

# ---------- 建目录 ----------

 def create_folder(self, parent_path, name):  
 return self.\_get(  
 api="SYNO.FileStation.CreateFolder", version="2", method="create",  
 folder_path=parent_path, name=name,  
 )  

# ---------- 删除 ----------

 def delete(self, nas_path):  
 return self.\_get(  
 api="SYNO.FileStation.Delete", version="2", method="delete",  
 path=nas_path,  
 )  
 def logout(self):  
 self.s.get(self.base, params={  
 "api": "SYNO.API.Auth", "version": "6", "method": "logout",  
 "session": "FileStation", "\_sid": self.sid,  
 })  

# 用法

if **name** == "\_\_main\_\_":  
 nas = SynologyFileStation("[nas.example.invalid](http://nas.example.invalid)", 443, "账号", "密码", use_https=True)  

# print("共享文件夹列表:", nas.list_shares())

 print(nas.list_dir("/HermesAgent"))  

# nas.upload(r"C:\\data\\report.xlsx", "/volume1/share")

# [nas.download](http://nas.download)("/volume1/share/report.xlsx", r"C:\\data\\report.xlsx")

# nas.write_text("hello nas", "/volume1/share", "test.txt")

 nas.logout()