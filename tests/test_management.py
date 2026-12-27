from io import BytesIO
from test_ayukost import API


class Management(API):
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
        raw = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII=")
        response = self.http.put(path+"/ktp",json={"version":1,"image":base64.b64encode(raw).decode()})
        self.assertEqual(response.status_code,200,response.text)
        import storage
        with storage.db() as con:
            encrypted = con.execute("SELECT ktp_encrypted FROM occupant_profiles WHERE room=1").fetchone()[0]
        self.assertNotEqual(encrypted,raw)
        self.assertEqual(storage.cipher().decrypt(encrypted),raw)
        result = self.http.get(path+"/ktp")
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
        pdf=self.http.get(path+"/export.pdf")
        self.assertEqual(pdf.status_code,200)
        self.assertTrue(pdf.content.startswith(b"%PDF-"))
