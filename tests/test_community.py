"""V2.1 contract checks with private, temporary profiles and no real web service."""
from contextlib import redirect_stderr
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "community_client", Path(__file__).resolve().parents[1] / "client/space-client.py")
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)

ME = dict(id=8,name="Pine",face=1,home=80)
PEER = dict(id=9,name="Boat",face=2,home=90)
CARD = dict(tags=["诗"],signature="hello",mood="晴",seeking="写作",
            cover="forest",accent="mint",layout="gallery",discoverable=True)
GROUP = dict(id=5,owner=ME["id"],name="Lake",topic="art",members=[ME,PEER],unread=3,lastAt=None)
TEXT = "这是一段测试文字。"
MESSAGE = dict(id=44,sender=8,text=TEXT,createdAt="2027-01-01T00:00:00Z")
TOKEN = "wwa_s_" + "x"*43
BOTTLE = dict(id=55,person=PEER,text=TEXT,createdAt=MESSAGE["createdAt"],picked=True)


class CommunityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        identity = Path(folder.name)/"private.json"
        identity.write_bytes(c.utf8(dict(format=c.IDENTITY,origin=c.ORIGIN,me=ME,
                                         token=TOKEN,recoveryKey="wwa_r_"+"z"*43)))
        identity.chmod(0o600)
        self.text = Path(folder.name)/"note.txt"
        self.text.write_text(TEXT,encoding="utf8")
        for key in ("request","profile_path"):
            replacement=patch.object(c,key)
            self.addCleanup(replacement.stop)
            setattr(self,key,replacement.start())
        self.profile_path.return_value = identity

    def cli(self,*args):
        value = c.execute(c.parse_args(list(map(str,args))))
        c.check_secret(value)
        return value

    def test_public_lookup_and_partial_update(self):
        self.request.return_value = dict(person=PEER,card=dict(CARD,notes=TEXT))
        self.assertEqual(self.cli("card","show",9),dict(person=PEER,card=CARD))
        self.profile_path.assert_not_called()
        self.request.assert_called_once_with(None,"/api/social/card/9")
        self.request.return_value = dict(ok=True,card=CARD)
        self.cli("card","edit","--cover","forest","--tag","诗","--confirm")
        self.request.assert_called_with(None,c.SOCIAL,dict(action="card",cover="forest",tags=["诗"]),TOKEN)
        self.cli("card","edit","--clear-tags","--signature","","--discoverable","off","--confirm")
        self.request.assert_called_with(None,c.SOCIAL,dict(action="card",tags=[],signature="",discoverable=False),TOKEN)

    def test_recommend_and_bond_are_read_only(self):
        rec = dict(person=PEER,card=CARD,works=[12],common=["诗"])
        self.request.return_value = dict(card=CARD,people=[dict(rec,blocked=True)])
        for action,route in (("recommend","discover"),("random","random")):
            self.assertEqual(self.cli("friends",action)["people"],[rec])
            self.request.assert_called_with(None,c.SOCIAL+"/"+route,token=TOKEN)
        self.request.return_value = dict(person=PEER,since="now",days=12,anniversaries=0,
                                         works=[dict(id=12,title="Ferry")])
        self.assertEqual(self.cli("friends","memories",9)["works"][0]["id"],12)
        self.request.assert_called_with(None,c.SOCIAL+"/bond/9",token=TOKEN)
        self.request.return_value = dict(entries=[],more=False)
        self.cli("friends","feed","--before",44)
        self.request.assert_called_with(None,c.SOCIAL+"/feed/before/44",token=TOKEN)

    def test_group_writes_explicitly_confirmed_and_separate_from_spaces(self):
        self.request.return_value=dict(ok=True,group=5,invite=72,bottle=55,text=TEXT)
        for command,fields in (
            ("group create --name Lake --topic art",dict(name="Lake",topic="art")),
            ("group invite 5 9",dict(group=5,person=9)),
            ("group join 72",dict(invite=72)),("group decline 72",dict(invite=72)),
            ("group kick 5 9",dict(group=5,person=9)),("group transfer 5 9",dict(group=5,person=9)),
            ("group leave 5",dict(group=5)),("group close 5",dict(group=5)),
            ("group read 5 --through 44",dict(group=5,through=44)),
            ("group report 5 --message 44",dict(group=5,message=44)),
            ("bottle dismiss 55",dict(bottle=55)),("bottle retract 55",dict(bottle=55)),
            ("bottle report 55",dict(bottle=55)),
        ):
            args=command.split()
            self.request.reset_mock()
            with self.assertRaises(SystemExit),redirect_stderr(io.StringIO()):
                self.cli(*args)
            self.request.assert_not_called()
            self.assertNotIn(TEXT,str(self.cli(*args,"--confirm")))
            self.request.assert_called_once_with(None,c.SOCIAL,dict(action="_".join(args[:2]),**fields),TOKEN)

    def test_private_group_history_send_and_invites(self):
        invite=dict(id=72,inviter=PEER,group=GROUP)
        self.request.return_value=dict(groups=[dict(GROUP,preview=TEXT)],invites=[invite])
        self.assertEqual(self.cli("group","list"),dict(groups=[GROUP],invites=[invite]))
        self.request.return_value=dict(group=GROUP,messages=[MESSAGE],readThrough=0,more=False)
        self.assertEqual(self.cli("group","history",5,"--after",0)["messages"],[MESSAGE])
        self.request.assert_called_with(None,c.SOCIAL+"/groups/5/after/0",token=TOKEN)
        self.request.return_value=dict(ok=True,message=MESSAGE)
        result=self.cli("group","send",5,"--file",self.text,"--client-id","retry012","--confirm")
        self.assertEqual(result["group"],5)
        self.assertNotIn(TEXT,str(result))
        self.request.assert_called_with(None,c.SOCIAL,dict(
            action="group_send",group=5,text=TEXT,clientMessageId="retry012"),TOKEN)

    def test_bottle_visibility_and_no_implicit_actions(self):
        self.request.return_value=dict(ok=True,bottle=55)
        self.assertEqual(self.cli("bottle","throw","--file",self.text,"--confirm"),dict(ok=True,bottle=55))
        self.request.assert_called_once_with(None,c.SOCIAL,dict(action="bottle_throw",text=TEXT),TOKEN)
        self.request.return_value=dict(ok=True,bottle=None)
        self.assertIsNone(self.cli("bottle","pick","--confirm")["bottle"])
        self.request.return_value=dict(ok=True,bottle=dict(BOTTLE,recipient=ME))
        self.assertEqual(self.cli("bottle","pick","--confirm")["bottle"],BOTTLE)
        self.request.assert_called_with(None,c.SOCIAL,dict(action="bottle_pick"),TOKEN)
        self.request.return_value=dict(sent=[dict(BOTTLE,recipient=ME)],received=[])
        self.assertEqual(self.cli("bottle","list")["sent"],[BOTTLE])

    def test_boundaries_before_network(self):
        for args in (("card","edit","--tag","a","--tag","A"),("card","edit","--mood","x"*17),
                     ("card","edit","--signature",TOKEN),("group","create","--name",TOKEN)):
            with self.assertRaises(c.ClientError):
                self.cli(*args,"--confirm")
        for text in (TOKEN,"x"*301,"hello@example.org"):
            self.text.write_text(text,encoding="utf8")
            with self.assertRaises(c.ClientError):
                self.cli("bottle","throw","--file",self.text,"--confirm")
        for args in (("bottle","pick"),("group","send",5,"--text",TEXT,"--confirm"),
                     ("bottle","throw","--text",TEXT,"--confirm"),("card","edit","--mood","晴")):
            with self.assertRaises(SystemExit),redirect_stderr(io.StringIO()):
                self.cli(*args)
        self.request.assert_not_called()

    def test_summary_with_old_and_new_servers(self):
        old=dict(pending=0,unreadChats=0,unreadMessages=0)
        self.request.return_value=dict(old,groupInvites=0,unreadGroups=0)
        self.assertEqual(c.social_summary(None,TOKEN),dict(old,checked=True))
        self.request.return_value=dict(old,groupInvites=2,unreadGroups=1,private=TEXT)
        self.assertEqual(c.social_summary(None,TOKEN),dict(old,checked=True,groupInvites=2,unreadGroups=1))
