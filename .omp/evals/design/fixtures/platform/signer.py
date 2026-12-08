class AttachmentSigner:
    def download(self, key, expires_in):
        if expires_in > 604_800:
            raise ValueError('signing duration exceeds provider maximum')
        return self.presign(key, expires_in)
