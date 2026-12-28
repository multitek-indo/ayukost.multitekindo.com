from io import BytesIO
from test_ayukost import APIBase


class Management(APIBase):
    def test_public_branding_is_name_only(self):
        name = 'Kos <Utama> & "Timur"'
        self.assertEqual(self.http.put("/api/management/property", json={"name": name}).status_code, 200)
        self.http.post("/api/logout", json={})
        result = self.http.get("/api/branding")
        self.assertEqual(result.json(), {"name": name})
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(self.http.put("/api/branding", json={"name": "x"}).status_code, 405)
        self.assertEqual(self.http.get("/api/management/property").status_code, 401)
        self.assertEqual(self.http.put("/api/management/property", json={"name": "x"}).status_code, 401)
        from PIL import Image
        icon = self.http.get("/favicon.ico")
        self.assertEqual(icon.status_code, 200)
        self.assertIn("icon", icon.headers["content-type"])
        self.assertEqual(Image.open(BytesIO(icon.content)).ico.sizes(), {(n, n) for n in (16,32,48,64)})

    def test_management_access(self):
        p = "/api/management/"
        self.assertEqual(self.http.put(p+"property", json={"name":"Uji Kos"}).status_code,200)
        self.assertEqual(self.state()["property_name"],"Uji Kos")
        self.assertEqual(self.http.put(p+"locations",json={"first":1,"last":10,"label":"LANTAI 1"}).status_code,200)
        self.assertEqual(self.state()["rooms"][9]["location"],"LANTAI 1")
        self.assertEqual(self.state()["rooms"][10]["location"],"")
        self.assertEqual(self.http.post("/api/users",json={"username":"operator","password":"test-password-123"}).status_code,200)
        self.login("operator","test-password-123")
        self.assertEqual(self.http.put(p+"property",json={"name":"X"}).status_code,403)
        self.assertEqual(self.http.put(p+"locations",json={"first":1,"last":1,"label":"X"}).status_code,403)
        self.http.post("/api/logout",json={})
        for path in ("property","locations","occupants/1","occupants/1/ktp","cashflow","cashflow/export.xlsx","cashflow/export.pdf"):
            self.assertEqual(self.http.get(p+path).status_code,401)

    def test_occupant_lifecycle(self):
        path="/api/management/occupants/1"
        payload={**self.lease,"phone":"08123","address":"Alamat uji","family_name":"Keluarga","family_phone":"08124"}
        self.assertEqual(self.http.put(path,json=payload).status_code,200)
        self.assertEqual(self.http.get(path).json()["profile"]["phone"],"08123")
        self.assertEqual(self.http.put(path+"/ktp",json={"version":1,"image":"invalid"}).status_code,400)
        self.assertEqual(self.http.put(path,json=payload).status_code,409)
        self.assertEqual(self.http.post("/api/rooms/1/end",json={"version":1}).status_code,200)
        self.assertIsNone(self.http.get(path).json()["profile"])

    def test_identity_roundtrip(self):
        import base64
        path = "/api/management/occupants/1"
        payload = {**self.lease, "phone":"08123", "address":"Alamat uji",
                   "family_name":"Keluarga", "family_phone":"08124"}
        self.assertEqual(self.http.put(path,json=payload).status_code,200)
        from PIL import Image
        # Previously accepted fixture has an invalid IDAT checksum.
        broken = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII="
        self.assertEqual(self.http.put(path+"/ktp", json={"version":1, "image":broken}).status_code, 400)
        out = BytesIO()
        Image.new("RGB", (16, 16), "blue").save(out, format="PNG")
        raw = out.getvalue()
        response = self.http.put(path+"/ktp",json={"version":1,"image":base64.b64encode(raw).decode()})
        self.assertEqual(response.status_code,200,response.text)
        import storage
        with storage.db() as con:
            encrypted = con.execute("SELECT ktp_encrypted FROM occupant_profiles WHERE room=1").fetchone()[0]
        self.assertNotEqual(encrypted,raw)
        self.assertEqual(storage.cipher().decrypt(encrypted),raw)
        self.assertEqual(self.http.get(path+"/ktp?version=1").status_code, 409)
        result = self.http.get(path+"/ktp?version=2")
        self.assertEqual(result.content,raw)
        self.assertEqual(result.headers["cache-control"],"no-store")
        self.assertEqual(self.http.post("/api/rooms/1/end",json={"version":2}).status_code,200)
        self.assertEqual(self.http.get(path+"/ktp").status_code,404)

    def test_cashflow_exports(self):
        from openpyxl import load_workbook
        path="/api/management/cashflow"
        entry={"day":"2027-01-08","direction":"income","amount":850000,"category":"=1+1","description":"Uji"}
        self.assertEqual(self.http.post(path,json=entry).status_code,200)
        self.assertEqual(self.http.post(path,json={**entry,"direction":"expense","amount":250000}).status_code,200)
        self.assertEqual(self.http.post(path,json={**entry,"amount":-1}).status_code,422)
        result=self.http.get(path).json()
        self.assertEqual((result["income"],result["expense"],result["net"]),(850000,250000,600000))
        x=self.http.get(path+"/export.xlsx")
        self.assertEqual(x.status_code,200)
        ws=load_workbook(BytesIO(x.content)).active
        self.assertEqual(ws["C7"].data_type,"s")
        self.assertEqual(ws["C7"].value,"=1+1")
        self.assertEqual(ws["E7"].value,850000)
        self.assertEqual(ws["B5"].value,600000)
        self.assertEqual(ws.auto_filter.ref,"A6:F8")
        self.assertEqual(ws.freeze_panes,"A7")
        pdf=self.http.get(path+"/export.pdf")
        self.assertEqual(pdf.status_code,200)
        self.assertTrue(pdf.content.startswith(b"%PDF-"))

    def test_lease_and_profile_same_version(self):
        path = "/api/management/occupants/1"
        self.add(grace=6, paid=1)
        self.assertEqual(self.http.post("/api/rooms/1/extend", json={"version":1}).status_code, 200)
        data = self.http.get(path).json()
        self.assertEqual((data["version"], data["paid"], data["grace"]), (2, 2, 6))
        payload = {**self.lease, "version":1, "phone":"1", "address":"A",
                   "family_name":"B", "family_phone":"2"}
        self.assertEqual(self.http.put(path, json=payload).status_code, 409)
        self.assertEqual(self.state()["rooms"][0]["paid"], 2)

    def test_cashflow_retry_and_upgrade(self):
        import storage
        import uuid
        path = "/api/management/cashflow"
        entry = {"day":"2027-01-08", "direction":"expense", "amount":30000,
                 "category":"Uji", "description":"Listrik"}
        with storage.db(True) as con:
            con.execute("DROP INDEX cashflow_request")
            con.execute("ALTER TABLE cashflow DROP COLUMN request_id")
            con.execute("INSERT INTO cashflow VALUES(1,'2027-01-08','income',100,'A','B','admin',1)")
        storage.migrate()
        storage.migrate()
        payload = {**entry, "request_id":str(uuid.uuid4())}
        first = self.http.post(path, json=payload)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json(), self.http.post(path, json=payload).json())
        self.assertEqual(self.http.post(path, json={**payload, "amount":100}).status_code, 409)
        result = self.http.get(path).json()
        self.assertEqual((result["income"], result["expense"], len(result["entries"])), (100, 30000, 2))
        self.assertNotIn("request_id", result["entries"][0])
        self.assertEqual(self.http.post(path, json=entry).status_code, 200)

    def test_wss_options(self):
        from mqtt_service import mqtt_connection_options
        self.assertEqual(mqtt_connection_options({"tls":True, "port":443}),
                         {"transport":"websockets", "websocket_path":"/mqtt"})
        self.assertEqual(mqtt_connection_options({"tls":True, "port":8883}), {"transport":"tcp"})
