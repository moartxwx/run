"""测试用凭证(取自企业微信官方文档《加解密方案说明》的示例参数)。

官方文档并未提供可直接照抄的密文常量,因此加密正确性由
tests/test_crypto.py 与独立实现 wechatpy 的双向互操作测试保证。
"""

CORP_ID = "wx5823bf96d3bd56c7"
TOKEN = "QDG6eK"
ENCODING_AES_KEY = "jWmYm7qr5nMoAUwZRjGtBxmz3KA1tkAj3ykkR6q2B2C"
TIMESTAMP = "1409659813"
NONCE = "1372623149"
ECHOSTR_PLAIN = "1616140317555161061"
