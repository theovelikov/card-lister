#!/usr/bin/env python3
"""
Backfill English display names (name_en) for Japanese Pokemon cards in the
SQLite database using multiple strategies:

1. Pokedex number -> English base name (from EN card database)
2. Trainer/Energy cross-reference by set_id+number or set_name_en+number
3. TCGdex EN API fallback
4. Known Japanese-to-English name mappings (including garbled translations)

Usage:
    python scripts/backfill_ja_name_en.py [--dry-run]
"""

import argparse
import json
import re
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.db.database import DB_PATH, get_connection

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "PokemonCardLister/1.0"})

# ---------------------------------------------------------------------------
# Strategy 4: Known name mappings
# ---------------------------------------------------------------------------

# All 151 Gen 1 Pokemon + common later-gen + common Trainer card names
KNOWN_NAMES: dict[str, str] = {
    # Gen 1 (001-151)
    "フシギダネ": "Bulbasaur",
    "フシギソウ": "Ivysaur",
    "フシギバナ": "Venusaur",
    "ヒトカゲ": "Charmander",
    "リザード": "Charmeleon",
    "リザードン": "Charizard",
    "ゼニガメ": "Squirtle",
    "カメール": "Wartortle",
    "カメックス": "Blastoise",
    "キャタピー": "Caterpie",
    "トランセル": "Metapod",
    "バタフリー": "Butterfree",
    "ビードル": "Weedle",
    "コクーン": "Kakuna",
    "スピアー": "Beedrill",
    "ポッポ": "Pidgey",
    "ピジョン": "Pidgeotto",
    "ピジョット": "Pidgeot",
    "コラッタ": "Rattata",
    "ラッタ": "Raticate",
    "オニスズメ": "Spearow",
    "オニドリル": "Fearow",
    "アーボ": "Ekans",
    "アーボック": "Arbok",
    "ピカチュウ": "Pikachu",
    "ライチュウ": "Raichu",
    "サンド": "Sandshrew",
    "サンドパン": "Sandslash",
    "ニドラン♀": "Nidoran♀",
    "ニドラン♂": "Nidoran♂",
    "ニドランm": "Nidoran♂",
    "ニドラン": "Nidoran",
    "ニドリーナ": "Nidorina",
    "ニドクイン": "Nidoqueen",
    "ニドリーノ": "Nidorino",
    "ニドキング": "Nidoking",
    "ピッピ": "Clefairy",
    "ピクシー": "Clefable",
    "ロコン": "Vulpix",
    "キュウコン": "Ninetales",
    "プリン": "Jigglypuff",
    "プクリン": "Wigglytuff",
    "ズバット": "Zubat",
    "ゴルバット": "Golbat",
    "ナゾノクサ": "Oddish",
    "クサイハナ": "Gloom",
    "ラフレシア": "Vileplume",
    "パラス": "Paras",
    "パラセクト": "Parasect",
    "コンパン": "Venonat",
    "モルフォン": "Venomoth",
    "ディグダ": "Diglett",
    "ダグトリオ": "Dugtrio",
    "ニャース": "Meowth",
    "ペルシアン": "Persian",
    "コダック": "Psyduck",
    "ゴルダック": "Golduck",
    "マンキー": "Mankey",
    "オコリザル": "Primeape",
    "ガーディ": "Growlithe",
    "ウインディ": "Arcanine",
    "ニョロモ": "Poliwag",
    "ニョロゾ": "Poliwhirl",
    "ニョロボン": "Poliwrath",
    "ケーシィ": "Abra",
    "ユンゲラー": "Kadabra",
    "フーディン": "Alakazam",
    "ワンリキー": "Machop",
    "ゴーリキー": "Machoke",
    "カイリキー": "Machamp",
    "マダツボミ": "Bellsprout",
    "ウツドン": "Weepinbell",
    "ウツボット": "Victreebel",
    "メノクラゲ": "Tentacool",
    "ドククラゲ": "Tentacruel",
    "イシツブテ": "Geodude",
    "ゴローン": "Graveler",
    "ゴローニャ": "Golem",
    "ポニータ": "Ponyta",
    "ギャロップ": "Rapidash",
    "ヤドン": "Slowpoke",
    "ヤドラン": "Slowbro",
    "コイル": "Magnemite",
    "レアコイル": "Magneton",
    "カモネギ": "Farfetch'd",
    "ドードー": "Doduo",
    "ドードリオ": "Dodrio",
    "パウワウ": "Seel",
    "ジュゴン": "Dewgong",
    "ベトベター": "Grimer",
    "ベトベトン": "Muk",
    "シェルダー": "Shellder",
    "パルシェン": "Cloyster",
    "ゴース": "Gastly",
    "ゴースト": "Haunter",
    "ゲンガー": "Gengar",
    "イワーク": "Onix",
    "スリープ": "Drowzee",
    "スリーパー": "Hypno",
    "クラブ": "Krabby",
    "キングラー": "Kingler",
    "ビリリダマ": "Voltorb",
    "マルマイン": "Electrode",
    "タマタマ": "Exeggcute",
    "ナッシー": "Exeggutor",
    "カラカラ": "Cubone",
    "ガラガラ": "Marowak",
    "サワムラー": "Hitmonlee",
    "エビワラー": "Hitmonchan",
    "ベロリンガ": "Lickitung",
    "ドガース": "Koffing",
    "マタドガス": "Weezing",
    "サイホーン": "Rhyhorn",
    "サイドン": "Rhydon",
    "ラッキー": "Chansey",
    "モンジャラ": "Tangela",
    "ガルーラ": "Kangaskhan",
    "タッツー": "Horsea",
    "シードラ": "Seadra",
    "トサキント": "Goldeen",
    "アズマオウ": "Seaking",
    "ヒトデマン": "Staryu",
    "スターミー": "Starmie",
    "バリヤード": "Mr. Mime",
    "ストライク": "Scyther",
    "ルージュラ": "Jynx",
    "エレブー": "Electabuzz",
    "ブーバー": "Magmar",
    "カイロス": "Pinsir",
    "ケンタロス": "Tauros",
    "コイキング": "Magikarp",
    "ギャラドス": "Gyarados",
    "ラプラス": "Lapras",
    "メタモン": "Ditto",
    "イーブイ": "Eevee",
    "シャワーズ": "Vaporeon",
    "サンダース": "Jolteon",
    "ブースター": "Flareon",
    "ポリゴン": "Porygon",
    "オムナイト": "Omanyte",
    "オムスター": "Omastar",
    "カブト": "Kabuto",
    "カブトプス": "Kabutops",
    "プテラ": "Aerodactyl",
    "カビゴン": "Snorlax",
    "フリーザー": "Articuno",
    "サンダー": "Zapdos",
    "ファイヤー": "Moltres",
    "ミニリュウ": "Dratini",
    "ハクリュー": "Dragonair",
    "カイリュー": "Dragonite",
    "ミュウツー": "Mewtwo",
    "ミュウ": "Mew",
    # Gen 2 (152-251)
    "チコリータ": "Chikorita",
    "ベイリーフ": "Bayleef",
    "メガニウム": "Meganium",
    "ヒノアラシ": "Cyndaquil",
    "マグマラシ": "Quilava",
    "バクフーン": "Typhlosion",
    "ワニノコ": "Totodile",
    "アリゲイツ": "Croconaw",
    "オーダイル": "Feraligatr",
    "オタチ": "Sentret",
    "オオタチ": "Furret",
    "ホーホー": "Hoothoot",
    "ヨルノズク": "Noctowl",
    "レディバ": "Ledyba",
    "レディアン": "Ledian",
    "イトマル": "Spinarak",
    "アリアドス": "Ariados",
    "クロバット": "Crobat",
    "チョンチー": "Chinchou",
    "ランターン": "Lanturn",
    "ピチュー": "Pichu",
    "ピィ": "Cleffa",
    "ププリン": "Igglybuff",
    "トゲピー": "Togepi",
    "トゲチック": "Togetic",
    "ネイティ": "Natu",
    "ネイティオ": "Xatu",
    "メリープ": "Mareep",
    "モココ": "Flaaffy",
    "デンリュウ": "Ampharos",
    "キレイハナ": "Bellossom",
    "マリル": "Marill",
    "マリルリ": "Azumarill",
    "ウソッキー": "Sudowoodo",
    "ニョロトノ": "Politoed",
    "ハネッコ": "Hoppip",
    "ポポッコ": "Skiploom",
    "ワタッコ": "Jumpluff",
    "エイパム": "Aipom",
    "ヒマナッツ": "Sunkern",
    "キマワリ": "Sunflora",
    "ヤンヤンマ": "Yanma",
    "ウパー": "Wooper",
    "ヌオー": "Quagsire",
    "エーフィ": "Espeon",
    "ブラッキー": "Umbreon",
    "ヤミカラス": "Murkrow",
    "ヤドキング": "Slowking",
    "ムウマ": "Misdreavus",
    "アンノーン": "Unown",
    "ソーナンス": "Wobbuffet",
    "キリンリキ": "Girafarig",
    "クヌギダマ": "Pineco",
    "フォレトス": "Forretress",
    "ノコッチ": "Dunsparce",
    "グライガー": "Gligar",
    "ハガネール": "Steelix",
    "ブルー": "Snubbull",
    "グランブル": "Granbull",
    "ハリーセン": "Qwilfish",
    "ハッサム": "Scizor",
    "ツボツボ": "Shuckle",
    "ヘラクロス": "Heracross",
    "ニューラ": "Sneasel",
    "ヒメグマ": "Teddiursa",
    "リングマ": "Ursaring",
    "マグマッグ": "Slugma",
    "マグカルゴ": "Magcargo",
    "ウリムー": "Swinub",
    "イノムー": "Piloswine",
    "サニーゴ": "Corsola",
    "テッポウオ": "Remoraid",
    "オクタン": "Octillery",
    "デリバード": "Delibird",
    "マンタイン": "Mantine",
    "エアームド": "Skarmory",
    "デルビル": "Houndour",
    "ヘルガー": "Houndoom",
    "キングドラ": "Kingdra",
    "ゴマゾウ": "Phanpy",
    "ドンファン": "Donphan",
    "ポリゴン2": "Porygon2",
    "オドシシ": "Stantler",
    "ドーブル": "Smeargle",
    "バルキー": "Tyrogue",
    "カポエラー": "Hitmontop",
    "ムチュール": "Smoochum",
    "エレキッド": "Elekid",
    "ブビィ": "Magby",
    "ミルタンク": "Miltank",
    "ハピナス": "Blissey",
    "ライコウ": "Raikou",
    "エンテイ": "Entei",
    "スイクン": "Suicune",
    "ヨーギラス": "Larvitar",
    "サナギラス": "Pupitar",
    "バンギラス": "Tyranitar",
    "ルギア": "Lugia",
    "ホウオウ": "Ho-Oh",
    "セレビィ": "Celebi",
    # Gen 3 (252-386)
    "キモリ": "Treecko",
    "ジュプトル": "Grovyle",
    "ジュカイン": "Sceptile",
    "アチャモ": "Torchic",
    "ワカシャモ": "Combusken",
    "バシャーモ": "Blaziken",
    "ミズゴロウ": "Mudkip",
    "ヌマクロー": "Marshtomp",
    "ラグラージ": "Swampert",
    "ポチエナ": "Poochyena",
    "グラエナ": "Mightyena",
    "ジグザグマ": "Zigzagoon",
    "マッスグマ": "Linoone",
    "ケムッソ": "Wurmple",
    "カラサリス": "Silcoon",
    "アゲハント": "Beautifly",
    "マユルド": "Cascoon",
    "ドクケイル": "Dustox",
    "ハスボー": "Lotad",
    "ハスブレロ": "Lombre",
    "ルンパッパ": "Ludicolo",
    "タネボー": "Seedot",
    "コノハナ": "Nuzleaf",
    "ダーテング": "Shiftry",
    "スバメ": "Taillow",
    "オオスバメ": "Swellow",
    "キャモメ": "Wingull",
    "ペリッパー": "Pelipper",
    "ラルトス": "Ralts",
    "キルリア": "Kirlia",
    "サーナイト": "Gardevoir",
    "アメタマ": "Surskit",
    "アメモース": "Masquerain",
    "キノココ": "Shroomish",
    "キノガッサ": "Breloom",
    "ナマケロ": "Slakoth",
    "ヤルキモノ": "Vigoroth",
    "ケッキング": "Slaking",
    "ツチニン": "Nincada",
    "テッカニン": "Ninjask",
    "ヌケニン": "Shedinja",
    "ゴニョニョ": "Whismur",
    "ドゴーム": "Loudred",
    "バクオング": "Exploud",
    "マクノシタ": "Makuhita",
    "ハリテヤマ": "Hariyama",
    "ルリリ": "Azurill",
    "ノズパス": "Nosepass",
    "エネコ": "Skitty",
    "エネコロロ": "Delcatty",
    "ヤミラミ": "Sableye",
    "クチート": "Mawile",
    "ココドラ": "Aron",
    "コドラ": "Lairon",
    "ボスゴドラ": "Aggron",
    "アサナン": "Meditite",
    "チャーレム": "Medicham",
    "ラクライ": "Electrike",
    "ライボルト": "Manectric",
    "プラスル": "Plusle",
    "マイナン": "Minun",
    "バルビート": "Volbeat",
    "イルミーゼ": "Illumise",
    "ロゼリア": "Roselia",
    "ゴクリン": "Gulpin",
    "マルノーム": "Swalot",
    "キバニア": "Carvanha",
    "サメハダー": "Sharpedo",
    "ホエルコ": "Wailmer",
    "ホエルオー": "Wailord",
    "ドンメル": "Numel",
    "バクーダ": "Camerupt",
    "コータス": "Torkoal",
    "バネブー": "Spoink",
    "ブーピッグ": "Grumpig",
    "パッチール": "Spinda",
    "ナックラー": "Trapinch",
    "ビブラーバ": "Vibrava",
    "フライゴン": "Flygon",
    "サボネア": "Cacnea",
    "ノクタス": "Cacturne",
    "チルット": "Swablu",
    "チルタリス": "Altaria",
    "ザングース": "Zangoose",
    "ハブネーク": "Seviper",
    "ルナトーン": "Lunatone",
    "ソルロック": "Solrock",
    "ドジョッチ": "Barboach",
    "ナマズン": "Whiscash",
    "ヘイガニ": "Corphish",
    "シザリガー": "Crawdaunt",
    "ヤジロン": "Baltoy",
    "ネンドール": "Claydol",
    "リリーラ": "Lileep",
    "ユレイドル": "Cradily",
    "アノプス": "Anorith",
    "アーマルド": "Armaldo",
    "ヒンバス": "Feebas",
    "ミロカロス": "Milotic",
    "ポワルン": "Castform",
    "カクレオン": "Kecleon",
    "カゲボウズ": "Shuppet",
    "ジュペッタ": "Banette",
    "ヨマワル": "Duskull",
    "サマヨール": "Dusclops",
    "トロピウス": "Tropius",
    "チリーン": "Chimecho",
    "アブソル": "Absol",
    "ソーナノ": "Wynaut",
    "ユキワラシ": "Snorunt",
    "オニゴーリ": "Glalie",
    "タマザラシ": "Spheal",
    "トドグラー": "Sealeo",
    "トドゼルガ": "Walrein",
    "パールル": "Clamperl",
    "ハンテール": "Huntail",
    "サクラビス": "Gorebyss",
    "ジーランス": "Relicanth",
    "ラブカス": "Luvdisc",
    "タツベイ": "Bagon",
    "コモルー": "Shelgon",
    "ボーマンダ": "Salamence",
    "ダンバル": "Beldum",
    "メタング": "Metang",
    "メタグロス": "Metagross",
    "レジロック": "Regirock",
    "レジアイス": "Regice",
    "レジスチル": "Registeel",
    "ラティアス": "Latias",
    "ラティオス": "Latios",
    "カイオーガ": "Kyogre",
    "グラードン": "Groudon",
    "レックウザ": "Rayquaza",
    "ジラーチ": "Jirachi",
    "デオキシス": "Deoxys",
    # Gen 4 (387-493)
    "ナエトル": "Turtwig",
    "ハヤシガメ": "Grotle",
    "ドダイトス": "Torterra",
    "ヒコザル": "Chimchar",
    "モウカザル": "Monferno",
    "ゴウカザル": "Infernape",
    "ポッチャマ": "Piplup",
    "ポッタイシ": "Prinplup",
    "エンペルト": "Empoleon",
    "ムックル": "Starly",
    "ムクバード": "Staravia",
    "ムクホーク": "Staraptor",
    "ビッパ": "Bidoof",
    "ビーダル": "Bibarel",
    "コロボーシ": "Kricketot",
    "コロトック": "Kricketune",
    "コリンク": "Shinx",
    "ルクシオ": "Luxio",
    "レントラー": "Luxray",
    "スボミー": "Budew",
    "ロズレイド": "Roserade",
    "ズガイドス": "Cranidos",
    "ラムパルド": "Rampardos",
    "タテトプス": "Shieldon",
    "トリデプス": "Bastiodon",
    "ミノムッチ": "Burmy",
    "ミノマダム": "Wormadam",
    "ガーメイル": "Mothim",
    "ミツハニー": "Combee",
    "ビークイン": "Vespiquen",
    "パチリス": "Pachirisu",
    "ブイゼル": "Buizel",
    "フローゼル": "Floatzel",
    "チェリンボ": "Cherubi",
    "チェリム": "Cherrim",
    "カラナクシ": "Shellos",
    "トリトドン": "Gastrodon",
    "フワンテ": "Drifloon",
    "フワライド": "Drifblim",
    "ミミロル": "Buneary",
    "ミミロップ": "Lopunny",
    "ムウマージ": "Mismagius",
    "ドンカラス": "Honchkrow",
    "ニャルマー": "Glameow",
    "ブニャット": "Purugly",
    "リーシャン": "Chingling",
    "スカンプー": "Stunky",
    "スカタンク": "Skuntank",
    "ドーミラー": "Bronzor",
    "ドータクン": "Bronzong",
    "ウソハチ": "Bonsly",
    "マネネ": "Mime Jr.",
    "ピンプク": "Happiny",
    "ペラップ": "Chatot",
    "ミカルゲ": "Spiritomb",
    "フカマル": "Gible",
    "ガバイト": "Gabite",
    "ガブリアス": "Garchomp",
    "ゴンベ": "Munchlax",
    "リオル": "Riolu",
    "ルカリオ": "Lucario",
    "ヒポポタス": "Hippopotas",
    "カバルドン": "Hippowdon",
    "スコルピ": "Skorupi",
    "ドラピオン": "Drapion",
    "グレッグル": "Croagunk",
    "ドクロッグ": "Toxicroak",
    "マスキッパ": "Carnivine",
    "ケイコウオ": "Finneon",
    "ネオラント": "Lumineon",
    "タマンタ": "Mantyke",
    "ユキカブリ": "Snover",
    "ユキノオー": "Abomasnow",
    "マニューラ": "Weavile",
    "ジバコイル": "Magnezone",
    "ベロベルト": "Lickilicky",
    "ドサイドン": "Rhyperior",
    "モジャンボ": "Tangrowth",
    "エレキブル": "Electivire",
    "ブーバーン": "Magmortar",
    "トゲキッス": "Togekiss",
    "メガヤンマ": "Yanmega",
    "リーフィア": "Leafeon",
    "グレイシア": "Glaceon",
    "グライオン": "Gliscor",
    "マンムー": "Mamoswine",
    "ポリゴンZ": "Porygon-Z",
    "エルレイド": "Gallade",
    "ダイノーズ": "Probopass",
    "ヨノワール": "Dusknoir",
    "ユキメノコ": "Froslass",
    "ロトム": "Rotom",
    "ユクシー": "Uxie",
    "エムリット": "Mesprit",
    "アグノム": "Azelf",
    "ディアルガ": "Dialga",
    "パルキア": "Palkia",
    "ヒードラン": "Heatran",
    "レジギガス": "Regigigas",
    "ギラティナ": "Giratina",
    "クレセリア": "Cresselia",
    "フィオネ": "Phione",
    "マナフィ": "Manaphy",
    "ダークライ": "Darkrai",
    "シェイミ": "Shaymin",
    "アルセウス": "Arceus",
    # Gen 5 (494-649)
    "ビクティニ": "Victini",
    "ツタージャ": "Snivy",
    "ジャノビー": "Servine",
    "ジャローダ": "Serperior",
    "ポカブ": "Tepig",
    "チャオブー": "Pignite",
    "エンブオー": "Emboar",
    "ミジュマル": "Oshawott",
    "フタチマル": "Dewott",
    "ダイケンキ": "Samurott",
    "ヨーテリー": "Lillipup",
    "ハーデリア": "Herdier",
    "ムーランド": "Stoutland",
    "チョロネコ": "Purrloin",
    "レパルダス": "Liepard",
    "ヤナップ": "Pansage",
    "ヤナッキー": "Simisage",
    "バオップ": "Pansear",
    "バオッキー": "Simisear",
    "ヒヤップ": "Panpour",
    "ヒヤッキー": "Simipour",
    "ムシャーナ": "Musharna",
    "ムンナ": "Munna",
    "マメパト": "Pidove",
    "ハトーボー": "Tranquill",
    "ケンホロウ": "Unfezant",
    "シママ": "Blitzle",
    "ゼブライカ": "Zebstrika",
    "ダンゴロ": "Roggenrola",
    "ガントル": "Boldore",
    "ギガイアス": "Gigalith",
    "コロモリ": "Woobat",
    "ココロモリ": "Swoobat",
    "モグリュー": "Drilbur",
    "ドリュウズ": "Excadrill",
    "ドッコラー": "Timburr",
    "ドテッコツ": "Gurdurr",
    "ローブシン": "Conkeldurr",
    "オタマロ": "Tympole",
    "ガマガル": "Palpitoad",
    "ガマゲロゲ": "Seismitoad",
    "ナゲキ": "Throh",
    "ダゲキ": "Sawk",
    "クルミル": "Sewaddle",
    "クルマユ": "Swadloon",
    "ハハコモリ": "Leavanny",
    "フシデ": "Venipede",
    "ホイーガ": "Whirlipede",
    "ペンドラー": "Scolipede",
    "モンメン": "Cottonee",
    "エルフーン": "Whimsicott",
    "チュリネ": "Petilil",
    "ドレディア": "Lilligant",
    "バスラオ": "Basculin",
    "メグロコ": "Sandile",
    "ワルビル": "Krokorok",
    "ワルビアル": "Krookodile",
    "ダルマッカ": "Darumaka",
    "ヒヒダルマ": "Darmanitan",
    "マラカッチ": "Maractus",
    "イシズマイ": "Dwebble",
    "イワパレス": "Crustle",
    "ズルッグ": "Scraggy",
    "ズルズキン": "Scrafty",
    "シンボラー": "Sigilyph",
    "デスマス": "Yamask",
    "デスカーン": "Cofagrigus",
    "プロトーガ": "Tirtouga",
    "アバゴーラ": "Carracosta",
    "アーケン": "Archen",
    "アーケオス": "Archeops",
    "ヤブクロン": "Trubbish",
    "ダストダス": "Garbodor",
    "ゾロア": "Zorua",
    "ゾロアーク": "Zoroark",
    "チラーミィ": "Minccino",
    "チラチーノ": "Cinccino",
    "ゴチム": "Gothita",
    "ゴチミル": "Gothorita",
    "ゴチルゼル": "Gothitelle",
    "ユニラン": "Solosis",
    "ダブラン": "Duosion",
    "ランクルス": "Reuniclus",
    "コアルヒー": "Ducklett",
    "スワンナ": "Swanna",
    "バニプッチ": "Vanillite",
    "バニリッチ": "Vanillish",
    "バイバニラ": "Vanilluxe",
    "シキジカ": "Deerling",
    "メブキジカ": "Sawsbuck",
    "エモンガ": "Emolga",
    "カブルモ": "Karrablast",
    "シュバルゴ": "Escavalier",
    "タマゲタケ": "Foongus",
    "モロバレル": "Amoonguss",
    "プルリル": "Frillish",
    "ブルンゲル": "Jellicent",
    "ママンボウ": "Alomomola",
    "バチュル": "Joltik",
    "デンチュラ": "Galvantula",
    "テッシード": "Ferroseed",
    "ナットレイ": "Ferrothorn",
    "ギアル": "Klink",
    "ギギアル": "Klang",
    "ギギギアル": "Klinklang",
    "シビシラス": "Tynamo",
    "シビビール": "Eelektrik",
    "シビルドン": "Eelektross",
    "リグレー": "Elgyem",
    "オーベム": "Beheeyem",
    "ヒトモシ": "Litwick",
    "ランプラー": "Lampent",
    "シャンデラ": "Chandelure",
    "キバゴ": "Axew",
    "オノンド": "Fraxure",
    "オノノクス": "Haxorus",
    "クマシュン": "Cubchoo",
    "ツンベアー": "Beartic",
    "フリージオ": "Cryogonal",
    "チョボマキ": "Shelmet",
    "アギルダー": "Accelgor",
    "マッギョ": "Stunfisk",
    "コジョフー": "Mienfoo",
    "コジョンド": "Mienshao",
    "ゴルーグ": "Golurk",
    "ゴビット": "Golett",
    "コマタナ": "Pawniard",
    "キリキザン": "Bisharp",
    "バッフロン": "Bouffalant",
    "ワシボン": "Rufflet",
    "ウォーグル": "Braviary",
    "バルチャイ": "Vullaby",
    "バルジーナ": "Mandibuzz",
    "クイタラン": "Heatmor",
    "アイアント": "Durant",
    "モノズ": "Deino",
    "ジヘッド": "Zweilous",
    "サザンドラ": "Hydreigon",
    "メラルバ": "Larvesta",
    "ウルガモス": "Volcarona",
    "コバルオン": "Cobalion",
    "テラキオン": "Terrakion",
    "ビリジオン": "Virizion",
    "トルネロス": "Tornadus",
    "ボルトロス": "Thundurus",
    "レシラム": "Reshiram",
    "ゼクロム": "Zekrom",
    "ランドロス": "Landorus",
    "キュレム": "Kyurem",
    "ケルディオ": "Keldeo",
    "メロエッタ": "Meloetta",
    "ゲノセクト": "Genesect",
    # Gen 6 (650-721)
    "ハリマロン": "Chespin",
    "ハリボーグ": "Quilladin",
    "ブリガロン": "Chesnaught",
    "フォッコ": "Fennekin",
    "テールナー": "Braixen",
    "マフォクシー": "Delphox",
    "ケロマツ": "Froakie",
    "ゲコガシラ": "Frogadier",
    "ゲッコウガ": "Greninja",
    "ホルビー": "Bunnelby",
    "ホルード": "Diggersby",
    "ヤヤコマ": "Fletchling",
    "ヒノヤコマ": "Fletchinder",
    "ファイアロー": "Talonflame",
    "コフキムシ": "Scatterbug",
    "コフーライ": "Spewpa",
    "ビビヨン": "Vivillon",
    "シシコ": "Litleo",
    "カエンジシ": "Pyroar",
    "フラベベ": "Flabébé",
    "フラエッテ": "Floette",
    "フラージェス": "Florges",
    "メェークル": "Skiddo",
    "ゴーゴート": "Gogoat",
    "ヤンチャム": "Pancham",
    "ゴロンダ": "Pangoro",
    "トリミアン": "Furfrou",
    "ニャスパー": "Espurr",
    "ニャオニクス": "Meowstic",
    "ヒトツキ": "Honedge",
    "ニダンギル": "Doublade",
    "ギルガルド": "Aegislash",
    "シュシュプ": "Spritzee",
    "フレフワン": "Aromatisse",
    "ペロッパフ": "Swirlix",
    "ペロリーム": "Slurpuff",
    "マーイーカ": "Inkay",
    "カラマネロ": "Malamar",
    "カメテテ": "Binacle",
    "ガメノデス": "Barbaracle",
    "クズモー": "Skrelp",
    "ドラミドロ": "Dragalge",
    "ウデッポウ": "Clauncher",
    "ブロスター": "Clawitzer",
    "エリキテル": "Helioptile",
    "エレザード": "Heliolisk",
    "チゴラス": "Tyrunt",
    "ガチゴラス": "Tyrantrum",
    "アマルス": "Amaura",
    "アマルルガ": "Aurorus",
    "ニンフィア": "Sylveon",
    "ルチャブル": "Hawlucha",
    "デデンネ": "Dedenne",
    "メレシー": "Carbink",
    "ヌメラ": "Goomy",
    "ヌメイル": "Sliggoo",
    "ヌメルゴン": "Goodra",
    "クレッフィ": "Klefki",
    "ボクレー": "Phantump",
    "オーロット": "Trevenant",
    "バケッチャ": "Pumpkaboo",
    "パンプジン": "Gourgeist",
    "カチコール": "Bergmite",
    "クレベース": "Avalugg",
    "オンバット": "Noibat",
    "オンバーン": "Noivern",
    "ゼルネアス": "Xerneas",
    "イベルタル": "Yveltal",
    "ジガルデ": "Zygarde",
    "ディアンシー": "Diancie",
    "フーパ": "Hoopa",
    "ボルケニオン": "Volcanion",
    # Gen 7 (722-809)
    "モクロー": "Rowlet",
    "フクスロー": "Dartrix",
    "ジュナイパー": "Decidueye",
    "ニャビー": "Litten",
    "ニャヒート": "Torracat",
    "ガオガエン": "Incineroar",
    "アシマリ": "Popplio",
    "オシャマリ": "Brionne",
    "アシレーヌ": "Primarina",
    "ツツケラ": "Pikipek",
    "ケララッパ": "Trumbeak",
    "ドデカバシ": "Toucannon",
    "ヤングース": "Yungoos",
    "デカグース": "Gumshoos",
    "アゴジムシ": "Grubbin",
    "デンヂムシ": "Charjabug",
    "クワガノン": "Vikavolt",
    "マケンカニ": "Crabrawler",
    "ケケンカニ": "Crabominable",
    "オドリドリ": "Oricorio",
    "アブリー": "Cutiefly",
    "アブリボン": "Ribombee",
    "イワンコ": "Rockruff",
    "ルガルガン": "Lycanroc",
    "ヨワシ": "Wishiwashi",
    "ヒドイデ": "Mareanie",
    "ドヒドイデ": "Toxapex",
    "ドロバンコ": "Mudbray",
    "バンバドロ": "Mudsdale",
    "シズクモ": "Dewpider",
    "オニシズクモ": "Araquanid",
    "カリキリ": "Fomantis",
    "ラランテス": "Lurantis",
    "ネマシュ": "Morelull",
    "マシェード": "Shiinotic",
    "ヤトウモリ": "Salandit",
    "エンニュート": "Salazzle",
    "ヌイコグマ": "Stufful",
    "キテルグマ": "Bewear",
    "アマカジ": "Bounsweet",
    "アママイコ": "Steenee",
    "アマージョ": "Tsareena",
    "キュワワー": "Comfey",
    "ヤレユータン": "Oranguru",
    "ナゲツケサル": "Passimian",
    "コソクムシ": "Wimpod",
    "グソクムシャ": "Golisopod",
    "スナバァ": "Sandygast",
    "シロデスナ": "Palossand",
    "ナマコブシ": "Pyukumuku",
    "タイプ：ヌル": "Type: Null",
    "シルヴァディ": "Silvally",
    "メテノ": "Minior",
    "ネッコアラ": "Komala",
    "バクガメス": "Turtonator",
    "トゲデマル": "Togedemaru",
    "ミミッキュ": "Mimikyu",
    "ハギギシリ": "Bruxish",
    "ジジーロン": "Drampa",
    "ダダリン": "Dhelmise",
    "ジャラコ": "Jangmo-o",
    "ジャランゴ": "Hakamo-o",
    "ジャラランガ": "Kommo-o",
    "タプ・コケコ": "Tapu Koko",
    "タプ・レヒレ": "Tapu Fini",
    "タプ・テテフ": "Tapu Lele",
    "タプ・ブル": "Tapu Bulu",
    "コスモッグ": "Cosmog",
    "コスモウム": "Cosmoem",
    "ソルガレオ": "Solgaleo",
    "ルナアーラ": "Lunala",
    "ウツロイド": "Nihilego",
    "マッシブーン": "Buzzwole",
    "フェローチェ": "Pheromosa",
    "デンジュモク": "Xurkitree",
    "テッカグヤ": "Celesteela",
    "カミツルギ": "Kartana",
    "アクジキング": "Guzzlord",
    "ネクロズマ": "Necrozma",
    "マギアナ": "Magearna",
    "マーシャドー": "Marshadow",
    "ベベノム": "Poipole",
    "アーゴヨン": "Naganadel",
    "ツンデツンデ": "Stakataka",
    "ズガドーン": "Blacephalon",
    "ゼラオラ": "Zeraora",
    "メルタン": "Meltan",
    "メルメタル": "Melmetal",
    # Gen 8 (810-905)
    "サルノリ": "Grookey",
    "バチンキー": "Thwackey",
    "ゴリランダー": "Rillaboom",
    "ヒバニー": "Scorbunny",
    "ラビフット": "Raboot",
    "エースバーン": "Cinderace",
    "メッソン": "Sobble",
    "ジメレオン": "Drizzile",
    "インテレオン": "Inteleon",
    "ホシガリス": "Skwovet",
    "ヨクバリス": "Greedent",
    "ココガラ": "Rookidee",
    "アオガラス": "Corvisquire",
    "アーマーガア": "Corviknight",
    "ウッウ": "Cramorant",
    "サシカマス": "Arrokuda",
    "カマスジョー": "Barraskewda",
    "ワンパチ": "Yamper",
    "パルスワン": "Boltund",
    "タンドン": "Rolycoly",
    "トロッゴン": "Carkol",
    "セキタンザン": "Coalossal",
    "ドラメシヤ": "Dreepy",
    "ドロンチ": "Drakloak",
    "ドラパルト": "Dragapult",
    "ザシアン": "Zacian",
    "ザマゼンタ": "Zamazenta",
    "ムゲンダイナ": "Eternatus",
    "ダクマ": "Kubfu",
    "ウーラオス": "Urshifu",
    "レジエレキ": "Regieleki",
    "レジドラゴ": "Regidrago",
    "ブリザポス": "Glastrier",
    "レイスポス": "Spectrier",
    "バドレックス": "Calyrex",
    # Gen 9 (906+)
    "ニャオハ": "Sprigatito",
    "ニャローテ": "Floragato",
    "マスカーニャ": "Meowscarada",
    "ホゲータ": "Fuecoco",
    "アチゲータ": "Crocalor",
    "ラウドボーン": "Skeledirge",
    "クワッス": "Quaxly",
    "ウェルカモ": "Quaxwell",
    "ウェーニバル": "Quaquaval",
    "グルトン": "Lechonk",
    "パフュートン": "Oinkologne",
    "タマンチュラ": "Tarountula",
    "ワナイダー": "Spidops",
    "マメバッタ": "Nymble",
    "エクスレッグ": "Lokix",
    "パモ": "Pawmi",
    "パモット": "Pawmo",
    "パーモット": "Pawmot",
    "ワッカネズミ": "Tandemaus",
    "イッカネズミ": "Maushold",
    "パピモッチ": "Fidough",
    "バウッツェル": "Dachsbun",
    "カルボウ": "Charcadet",
    "グレンアルマ": "Armarouge",
    "ソウブレイズ": "Ceruledge",
    "ミニーブ": "Smoliv",
    "オリーニョ": "Dolliv",
    "オリーヴァ": "Arboliva",
    "イキリンコ": "Squawkabilly",
    "コジオ": "Nacli",
    "ジオヅム": "Naclstack",
    "キョジオーン": "Garganacl",
    "ズピカ": "Tadbulb",
    "ハラバリー": "Bellibolt",
    "カイデン": "Wattrel",
    "タイカイデン": "Kilowattrel",
    "オラチフ": "Maschiff",
    "マフィティフ": "Mabosstiff",
    "シルシュルー": "Shroodle",
    "タギングル": "Grafaiai",
    "アノクサ": "Bramblin",
    "アノホラグサ": "Brambleghast",
    "ノノクラゲ": "Toedscool",
    "リククラゲ": "Toedscruel",
    "ガケガニ": "Klawf",
    "カプサイジ": "Capsakid",
    "スコヴィラン": "Scovillain",
    "シガロコ": "Rellor",
    "ベラカス": "Rabsca",
    "ヒラヒナ": "Flittle",
    "クエスパトラ": "Espathra",
    "カヌチャン": "Tinkatink",
    "ナカヌチャン": "Tinkatuff",
    "デカヌチャン": "Tinkaton",
    "ウミディグダ": "Wiglett",
    "ウミトリオ": "Wugtrio",
    "オトシドリ": "Bombirdier",
    "ドオー": "Clodsire",
    "キラーメ": "Glimmet",
    "キラフロル": "Glimmora",
    "ボチ": "Greavard",
    "ハカドッグ": "Houndstone",
    "カラミンゴ": "Flamigo",
    "ミミズズ": "Orthworm",
    "セビエ": "Frigibax",
    "セゴール": "Arctibax",
    "セグレイス": "Baxcalibur",
    "ヘイラッシャ": "Dondozo",
    "シャリタツ": "Tatsugiri",
    "コノヨザル": "Annihilape",
    "ドドゲザン": "Kingambit",
    "イダイナキバ": "Great Tusk",
    "サケブシッポ": "Scream Tail",
    "アラブルタケ": "Brute Bonnet",
    "ハバタクカミ": "Flutter Mane",
    "チヲハウハネ": "Slither Wing",
    "スナノケガワ": "Sandy Shocks",
    "テツノワダチ": "Iron Treads",
    "テツノツツミ": "Iron Bundle",
    "テツノカイナ": "Iron Hands",
    "テツノコウベ": "Iron Jugulis",
    "テツノドクガ": "Iron Moth",
    "テツノイバラ": "Iron Thorns",
    "テツノブジン": "Iron Valiant",
    "コライドン": "Koraidon",
    "ミライドン": "Miraidon",
    "イーユイ": "Chi-Yu",
    "チオンジェン": "Wo-Chien",
    "パオジアン": "Chien-Pao",
    "ディンルー": "Ting-Lu",
    "トドロクツキ": "Roaring Moon",
    "テツノイサハ": "Iron Leaves",
    "オーガポン": "Ogerpon",
    "テラパゴス": "Terapagos",
    "ブリジュラス": "Archaludon",
    "カミッチュ": "Dipplin",
    "チャデス": "Poltchageist",
    "ヤバソチャ": "Sinistcha",
    "イイネイヌ": "Okidogi",
    "マシマシラ": "Munkidori",
    "キチキギス": "Fezandipiti",
    "モモワロウ": "Pecharunt",
    "テツノカシラ": "Iron Crown",
    "ウガツホムラ": "Gouging Fire",
    "タケルライコ": "Raging Bolt",
    # Common Trainer card names (Japanese -> English)
    "ポーション": "Potion",
    "スーパーポーション": "Super Potion",
    "スイッチ": "Switch",
    "エネルギー除去": "Energy Removal",
    "超エネルギー除去": "Super Energy Removal",
    "エネルギー検索": "Energy Search",
    "フルヒール": "Full Heal",
    "プラスパワー": "PlusPower",
    "ディフェンダー": "Defender",
    "ポケモンセンター": "Pokemon Center",
    "ポケモンフルート": "Pokemon Flute",
    "メンテナンス": "Maintenance",
    "デボルブスプレー": "Devolution Spray",
    "アイテムファインダー": "Item Finder",
    "オーク教授": "Professor Oak",
    "ポケモンブリーダー": "Pokemon Breeder",
    "ポケモン交換おじさん": "Pokemon Trader",
    "ポケモン育て屋さん": "Pokemon Breeder",
    "ふしぎなアメ": "Rare Candy",
    "博士の研究": "Professor's Research",
    "ボスの指令": "Boss's Orders",
    "ハイパーボール": "Ultra Ball",
    "ネストボール": "Nest Ball",
    "クイックボール": "Quick Ball",
    "レベルボール": "Level Ball",
    "しんかのおこう": "Evolution Incense",
    "ポケモンいれかえ": "Switch",
    "ボスの司令": "Boss's Orders",
    "ナンジャモ": "Iono",
    "ネモ": "Nemona",
    "ペパー": "Arven",
    "オモダカ": "Geeta",
    "リップ": "Rika",
    "ジニア": "Jacq",
    "キハダ": "Dendra",
    "セイボリー": "Avery",
    "チャンピオンロード": "Champion Road",
    "サポーター": "Supporter",
    "カスミ": "Misty",
    "タケシ": "Brock",
    "マチス": "Lt. Surge",
    "エリカ": "Erika",
    "キョウ": "Koga",
    "ナツメ": "Sabrina",
    "カツラ": "Blaine",
    "サカキ": "Giovanni",
    "N": "N",
    "グズマ": "Guzma",
    "リーリエ": "Lillie",
    "シロナ": "Cynthia",
    "マリィ": "Marnie",
    "ダンデ": "Leon",
    "セレナ": "Serena",
    "ミモザ": "Miriam",
    "シンオウ神殿": "Temple of Sinnoh",
    "カイ": "Irida",
    "ツツジ": "Roxanne",
    "メロン": "Melony",
    "ヒガナ": "Zinnia",
    "クララ": "Klara",
    # Energy cards
    "基本草エネルギー": "Grass Energy",
    "基本炎エネルギー": "Fire Energy",
    "基本水エネルギー": "Water Energy",
    "基本雷エネルギー": "Lightning Energy",
    "基本超エネルギー": "Psychic Energy",
    "基本闘エネルギー": "Fighting Energy",
    "基本悪エネルギー": "Darkness Energy",
    "基本鋼エネルギー": "Metal Energy",
    "基本フェアリーエネルギー": "Fairy Energy",
    "ダブル無色エネルギー": "Double Colorless Energy",
    "レインボーエネルギー": "Rainbow Energy",
    "リサイクルエネルギー": "Recycle Energy",
    "ユニットエネルギー": "Unit Energy",
}

# Garbled/machine-translated Japanese names -> English names
# These appear in TCGdex data where names were poorly translated
GARBLED_NAMES: dict[str, str] = {
    # Garbled Pokemon names
    "ブルバサウルス": "Bulbasaur",  # phonetic "Bulbasaurus"
    "アイビサウルス": "Ivysaur",  # phonetic "Ivysaurus"
    "金星": "Venusaur",  # "Venus"
    "チャーマンダー": "Charmander",  # phonetic "Charmander"
    "チャームレオン": "Charmeleon",  # phonetic
    "カリザード": "Charizard",  # phonetic "Charizard"
    "雑草": "Weedle",  # "Weed"
    "うなり声": "Growlithe",  # "Growl"
    "アルカニン": "Arcanine",  # phonetic "Arcanine"
    "爆風": "Blastoise",  # "Blast"
    "蝶": "Butterfree",  # "Butterfly"
    "槍": "Spearow",  # "Spear"
    "恐れて": "Fearow",  # "Fear"
    "奇妙な": "Oddish",  # "Odd/Strange"
    "暗闇": "Gloom",  # "Darkness/Gloom"
    "軽い毒": "Venomoth",  # "Light poison"
    "砂利": "Graveler",  # "Gravel"
    "催眠": "Hypno",  # "Hypnosis"
    "電極": "Electrode",  # "Electrode" (kanji)
    "おしっこ": "Weezing",  # garbled
    "馬": "Horsea",  # "Horse"
    "航海": "Seaking",  # "Sailing"
    "同上": "Ditto",  # "Ditto" (the word)
    "染色": "Typhlosion",  # garbled
    "光から光": "Togetic",  # "Light from light"
    "政治": "Politoed",  # "Politic"
    "未作外": "Unown",  # garbled
    "未知": "Unown",  # "Unknown"
    "猟犬": "Houndoom",  # "Hound"
    "幼虫": "Larvitar",  # "Larva"
    "美しい": "Beautifly",  # "Beautiful"
    "気まぐれ": "Dustox",  # "Whimsical"
    "種子": "Seedot",  # "Seed"
    "仮面舞踏会": "Masquerain",  # "Masquerade"
    "大声で": "Loudred",  # "Loudly"
    "麻山": "Hariyama",  # garbled
    "瞑想": "Meditite",  # "Meditation"
    "電気": "Electrike",  # "Electric"
    "照らされます": "Illumise",  # "Illuminated"
    "ゆっくりと": "Cradily",  # "Slowly"
    "絶対": "Absol",  # "Absolute"
    "タンゲラ": "Tangela",  # phonetic
    "マグマー": "Magmar",  # phonetic
    "メタポッド": "Metapod",  # phonetic
    "カクナ": "Kakuna",  # phonetic
    "ニドランm": "Nidoran♂",  # m for male
    "ドラゴナイト": "Dragonite",  # phonetic "Dragonite"
    "ドラゴンエア": "Dragonair",  # phonetic "Dragonair"
    "ドラチーニ": "Dratini",  # phonetic "Dratini"
    "スローブロ": "Slowbro",  # phonetic "Slowbro"
    "マチョーク": "Machoke",  # phonetic "Machoke"
    "マチャンプ": "Machamp",  # phonetic "Machamp"
    "ラティテート": "Raticate",  # phonetic "Raticate"
    "ペルシャ語": "Persian",  # "Persian language"
    "ベルスプラウト": "Bellsprout",  # phonetic "Bellsprout"
    "ヴィックツリーベル": "Victreebel",  # phonetic "Victreebel"
    "ポリワグ": "Poliwag",  # phonetic
    "スキタイヤー": "Scyther",  # phonetic "Scyther"
    "テンタクルエル": "Tentacruel",  # phonetic
    "ゴールデン": "Goldeen",  # phonetic "Golden"
    "マジカルプ": "Magikarp",  # phonetic "Magikarp"
    "デューゴン": "Dewgong",  # phonetic "Dewgong"
    "シードラ": "Seadra",  # listed but also in KNOWN_NAMES
    "フレレオン": "Flareon",  # phonetic "Flareon"
    "ジョルテオン": "Jolteon",  # phonetic "Jolteon"
    "ティラニター": "Tyranitar",  # phonetic "Tyranitar"
    "サラメンス": "Salamence",  # phonetic "Salamence"
    "ベルダム": "Beldum",  # phonetic
    "メタン": "Metang",  # phonetic
    "触手": "Tentacool",  # "Tentacle"
    "暗いオマニテ": "Dark Omanyte",  # from garbled "dark" prefix
    "マグネミテ": "Magnemite",  # phonetic
    "ジオドード": "Geodude",  # phonetic
    # Garbled prefix patterns
    "暗い": "Dark",  # Japanese "dark" used as prefix
    "軽い": "Light",  # Japanese "light" used as prefix
    # Garbled trainer/item names
    "請求書": "Bill",  # "Invoice/Bill"
    "復活します": "Revive",  # "Revive"
    "詐欺師オーク教授": "Impostor Professor Oak",
    "新しいpokedex": "New Pokédex",  # half-translated
    "ロケットのモルト": "Rocket's Moltres",  # partial translation
    "プライスのarticuno": "Pryce's Articuno",  # partial
    "風の突風": "Gust of Wind",  # "Gust of Wind"
    "コンピューター検索": "Computer Search",  # "Computer Search"
    "ポケモントレーダー": "Pokemon Trader",  # "Pokemon Trader"
    "ラス": "Lass",  # "Lass"
    "二重の無色のエネルギー": "Double Colorless Energy",
    "すくい上げます": "Scoop Up",  # "Scoop Up"
    "草のエネルギー": "Grass Energy",
    "火エネルギー": "Fire Energy",
    "水エネルギー": "Water Energy",
    "稲妻エネルギー": "Lightning Energy",
    "サイキックエネルギー": "Psychic Energy",
    "エネルギーとの戦い": "Fighting Energy",
    "ポークボール": "Poke Ball",  # phonetic
    "神秘的な化石": "Mysterious Fossil",
    "リサイクル": "Recycle",
    "富士通り": "Mr. Fuji",  # garbled "Fuji"
    "ギャンブラー": "Gambler",
    "寝る！": "Sleep!",  # Rocket's trap card
    "掘り": "Digger",  # "Dig"
    "チャレンジ！": "Challenge!",
    "ポーションエネルギー": "Potion Energy",
    "詐欺師オークの復ven": "Impostor Oak's Revenge",
    "毎晩のごみ走り": "Nightly Garbage Run",
    "上司のやり方": "The Boss's Way",
    "フルヒールエネルギー": "Full Heal Energy",
    "これがチームロケットが来ます！": "Here Comes Team Rocket!",
    "ロケットのスニーク攻撃": "Rocket's Sneak Attack",
    "想起": "Recall",  # "Recall/Remember"
    "狭いジム": "Narrow Gym",
    "ミスティの涙": "Misty's Tears",
    "埋もれた化石": "Buried Fossil",
    "pokedex": "Pokédex",
    "メガトンブロアー": "Megaton Blower",
    "メガシグナル": "Mega Signal",
    # Common partial translations that appear in the DB
    "Rocket's": "Rocket's",
    "Brock's": "Brock's",
    "Misty's": "Misty's",
    "Erika's": "Erika's",
    "Surge's": "Lt. Surge's",
    "ブロックの": "Brock's",
    "ミスティの": "Misty's",
    "エリカの": "Erika's",
    "Surgeの": "Lt. Surge's",
    "コガの": "Koga's",
    "ナツメの": "Sabrina's",
    "カツラの": "Blaine's",
    "サカキの": "Giovanni's",
    "ロケットの": "Rocket's",
    "ブレインの": "Blaine's",
    "ウィルの": "Will's",
    "ジョバンニの": "Giovanni's",
    "giovanniの": "Giovanni's",
    # Gym names
    "ジョバンニの首尾": "Giovanni's Nidoking",  # garbled
    "コガのピッジー": "Koga's Pidgey",
}

# Pokemon suffix patterns (ordered longest first to match greedily)
SUFFIX_PATTERNS = [
    ("VMAX", "VMAX"),
    ("VSTAR", "VSTAR"),
    ("V-UNION", "V-UNION"),
    ("V", "V"),
    ("GX", "-GX"),
    ("EX", "-EX"),
    ("ex", " ex"),
    ("BREAK", " BREAK"),
    ("LV.X", " LV.X"),
    ("δ", " δ"),
    (" SP", " SP"),
]

# Japanese bracket suffix patterns
BRACKET_SUFFIX_RE = re.compile(r"（(デルタ種|[A-Za-z.]+\d*|HR|SR|UR|[cCuU])）$")

# Mega pattern: メガ{name}ex -> M {English name}-EX
MEGA_PREFIX_RE = re.compile(r"^メガ(.+?)(?:ex|EX)?$")


def build_pokedex_to_name(conn: sqlite3.Connection) -> dict[int, str]:
    """Build a mapping from Pokedex number to the most common base English name.

    For each Pokedex number, find the shortest/simplest name (no suffixes or
    prefixes) that appears most commonly among English cards.
    """
    rows = conn.execute("""
        SELECT name, national_pokedex_numbers
        FROM cards
        WHERE language = 'en'
          AND national_pokedex_numbers IS NOT NULL
          AND national_pokedex_numbers != '[]'
          AND name IS NOT NULL AND name != ''
    """).fetchall()

    pdex_names: dict[int, Counter] = {}
    for row in rows:
        try:
            nums = json.loads(row["national_pokedex_numbers"])
        except (json.JSONDecodeError, TypeError):
            continue
        if len(nums) != 1:
            continue
        num = nums[0]
        name = row["name"]
        if num not in pdex_names:
            pdex_names[num] = Counter()
        pdex_names[num][name] += 1

    # For each number, pick the base name:
    # Prefer names that don't have suffixes/prefixes (shortest is often the base)
    result: dict[int, str] = {}
    suffix_markers = [
        " ex",
        "-EX",
        " V",
        " VMAX",
        " VSTAR",
        "-GX",
        " BREAK",
        " LV.X",
        " δ",
        " SP",
        "M ",
        "Mega ",
        "Dark ",
        "Light ",
        "Alolan ",
        "Galarian ",
        "Hisuian ",
        "Paldean ",
        "Shining ",
        "Radiant ",
        "Special Delivery ",
        "'s ",
    ]

    for num, counter in pdex_names.items():
        # Filter to names without suffixes/prefixes
        base_candidates = {}
        for name, count in counter.items():
            is_base = True
            for marker in suffix_markers:
                if marker in name or name.startswith(marker.strip()):
                    is_base = False
                    break
            if name.startswith(("M ", "Mega ")):
                is_base = False
            if is_base:
                base_candidates[name] = count

        if base_candidates:
            # Pick the most common base name; tiebreak by shortest
            best = max(base_candidates.items(), key=lambda x: (x[1], -len(x[0])))
            result[num] = best[0]
        else:
            # Fallback: pick the shortest name overall
            shortest = min(counter.keys(), key=len)
            result[num] = shortest

    return result


def extract_suffix(ja_name: str) -> tuple[str, str]:
    """Extract the base name and suffix from a Japanese card name.

    Returns (base_name, en_suffix) where en_suffix includes proper formatting.
    """
    # Check bracket suffixes first: e.g. "フレレオン（デルタ種）"
    bracket_match = BRACKET_SUFFIX_RE.search(ja_name)
    bracket_suffix = ""
    working_name = ja_name
    if bracket_match:
        bracket_content = bracket_match.group(1)
        working_name = ja_name[: bracket_match.start()]
        if bracket_content == "デルタ種":
            bracket_suffix = " δ"
        # Other bracket suffixes like (LV.16) are level indicators, not name suffixes

    # Check standard suffixes
    for ja_suf, en_suf in SUFFIX_PATTERNS:
        if working_name.endswith(ja_suf):
            base = working_name[: -len(ja_suf)].rstrip()
            return base, en_suf + bracket_suffix
    return working_name, bracket_suffix


def resolve_name_from_pokedex(
    ja_name: str,
    pokedex_nums: list[int],
    pdex_map: dict[int, str],
) -> str | None:
    """Try to resolve an English name for a Japanese card using Pokedex mapping."""
    if not pokedex_nums or len(pokedex_nums) != 1:
        return None

    pdex_num = pokedex_nums[0]
    en_base = pdex_map.get(pdex_num)
    if not en_base:
        return None

    # Check for Mega evolution pattern: メガ{pokemon_name}ex -> M {English name}-EX
    # But NOT for Pokemon whose actual name starts with メガ (e.g. メガニウム=Meganium,
    # メガヤンマ=Yanmega). We distinguish by checking if the inner name (after メガ)
    # maps to a known Pokemon AND the full name has an ex/EX suffix (Mega evolutions
    # always have the ex suffix). Pokemon like メガニウム don't end in ex.
    mega_match = MEGA_PREFIX_RE.match(ja_name)
    if mega_match and (ja_name.endswith(("ex", "EX"))):
        inner = mega_match.group(1)
        inner_en = KNOWN_NAMES.get(inner) or GARBLED_NAMES.get(inner)
        if inner_en:
            # This is a true Mega evolution: メガリザードンex -> M Charizard-EX
            return f"M {inner_en}-EX"

    # Extract suffix
    base, suffix = extract_suffix(ja_name)

    # Check for possessive/prefix patterns: "エリカの{name}" -> "Erika's {name}"
    prefix = ""
    for ja_prefix, en_prefix in GARBLED_NAMES.items():
        if ja_prefix.endswith("の") and base.startswith(ja_prefix):
            prefix = en_prefix + " "
            base = base[len(ja_prefix) :]
            break

    # Check for "暗い" (Dark) prefix
    if base.startswith("暗い"):
        prefix = "Dark "
        base = base[2:]
    elif base.startswith("軽い"):
        prefix = "Light "
        base = base[2:]

    return f"{prefix}{en_base}{suffix}"


def resolve_garbled_name(ja_name: str) -> str | None:
    """Try to resolve garbled/machine-translated names."""
    # Direct match in garbled names dict
    if ja_name in GARBLED_NAMES:
        return GARBLED_NAMES[ja_name]

    # Check garbled names with suffix extraction
    base, suffix = extract_suffix(ja_name)

    # Check for Mega prefix on garbled base
    mega_match = MEGA_PREFIX_RE.match(base if not suffix else ja_name.rstrip("exEX"))
    if mega_match:
        inner = mega_match.group(1)
        if inner in GARBLED_NAMES:
            en_name = GARBLED_NAMES[inner]
            return f"M {en_name}-EX"
        if inner in KNOWN_NAMES:
            en_name = KNOWN_NAMES[inner]
            return f"M {en_name}-EX"

    # Check for possessive prefix + garbled base
    for ja_prefix, en_prefix in list(GARBLED_NAMES.items()):
        if ja_prefix.endswith("の") and base.startswith(ja_prefix):
            remainder = base[len(ja_prefix) :]
            # Try to resolve the remainder
            if remainder in GARBLED_NAMES:
                return f"{en_prefix} {GARBLED_NAMES[remainder]}{suffix}"
            if remainder in KNOWN_NAMES:
                return f"{en_prefix} {KNOWN_NAMES[remainder]}{suffix}"
            # Check if remainder is already English
            if re.match(r"^[A-Za-z]", remainder):
                return f"{en_prefix} {remainder}{suffix}"

    # Check "暗い" prefix + garbled base
    if base.startswith("暗い"):
        inner = base[2:]
        if inner in GARBLED_NAMES:
            return f"Dark {GARBLED_NAMES[inner]}{suffix}"
        if inner in KNOWN_NAMES:
            return f"Dark {KNOWN_NAMES[inner]}{suffix}"
        # Check if inner is already English
        if re.match(r"^[A-Za-z]", inner):
            return f"Dark {inner}{suffix}"

    if base.startswith("軽い"):
        inner = base[2:]
        if inner in GARBLED_NAMES:
            return f"Light {GARBLED_NAMES[inner]}{suffix}"
        if inner in KNOWN_NAMES:
            return f"Light {KNOWN_NAMES[inner]}{suffix}"
        if re.match(r"^[A-Za-z]", inner):
            return f"Light {inner}{suffix}"

    # Direct lookup in garbled dict for base
    if base in GARBLED_NAMES:
        return f"{GARBLED_NAMES[base]}{suffix}"

    return None


def resolve_known_name(ja_name: str) -> str | None:
    """Try to resolve using the known name mappings."""
    # Direct match
    if ja_name in KNOWN_NAMES:
        return KNOWN_NAMES[ja_name]

    # Extract suffix and try base
    base, suffix = extract_suffix(ja_name)

    # Check Mega prefix
    mega_match = MEGA_PREFIX_RE.match(ja_name)
    if mega_match:
        inner = mega_match.group(1)
        if inner in KNOWN_NAMES:
            return f"M {KNOWN_NAMES[inner]}-EX"

    # Check possessive prefix
    for ja_prefix_key in [
        "エリカの",
        "ブロックの",
        "ミスティの",
        "コガの",
        "ナツメの",
        "カツラの",
        "サカキの",
        "ロケットの",
        "ブレインの",
        "ウィルの",
    ]:
        if base.startswith(ja_prefix_key):
            en_prefix = GARBLED_NAMES.get(ja_prefix_key, ja_prefix_key)
            remainder = base[len(ja_prefix_key) :]
            if remainder in KNOWN_NAMES:
                return f"{en_prefix} {KNOWN_NAMES[remainder]}{suffix}"
            if remainder in GARBLED_NAMES:
                return f"{en_prefix} {GARBLED_NAMES[remainder]}{suffix}"

    # Dark/Light prefix
    if base.startswith("暗い"):
        inner = base[2:]
        if inner in KNOWN_NAMES:
            return f"Dark {KNOWN_NAMES[inner]}{suffix}"
    if base.startswith("軽い"):
        inner = base[2:]
        if inner in KNOWN_NAMES:
            return f"Light {KNOWN_NAMES[inner]}{suffix}"

    # Try base name lookup
    if base in KNOWN_NAMES:
        return f"{KNOWN_NAMES[base]}{suffix}"

    return None


def strategy_1_pokedex(conn: sqlite3.Connection) -> int:
    """Strategy 1: Pokedex number -> English name from EN card database."""
    print("\n=== Strategy 1: Pokedex Number -> English Name ===")

    pdex_map = build_pokedex_to_name(conn)
    print(f"  Built Pokedex map with {len(pdex_map)} entries")

    # Get all JA cards needing name_en with Pokedex numbers
    rows = conn.execute("""
        SELECT id, name, national_pokedex_numbers
        FROM cards
        WHERE language = 'ja' AND name_en IS NULL
          AND national_pokedex_numbers IS NOT NULL
          AND national_pokedex_numbers != '[]'
    """).fetchall()

    updates = []
    for row in rows:
        try:
            pokedex_nums = json.loads(row["national_pokedex_numbers"])
        except (json.JSONDecodeError, TypeError):
            continue

        en_name = resolve_name_from_pokedex(row["name"], pokedex_nums, pdex_map)
        if en_name:
            updates.append((en_name, row["id"]))

    # Batch update
    if updates:
        conn.executemany("UPDATE cards SET name_en = ? WHERE id = ?", updates)
        conn.commit()

    print(f"  Updated {len(updates)} cards via Pokedex mapping")
    return len(updates)


def strategy_2_set_number_crossref(conn: sqlite3.Connection) -> int:
    """Strategy 2: Cross-reference Trainer/Energy cards by set+number.

    Only Trainer/Energy EN cards are copied: Japanese set numbering does not line
    up with English, so cross-referencing Pokemon by number grafts a wrong species
    onto the JA row. Rows without a Japanese ``name`` are skipped as an extra guard
    (a JA card with no ``name`` has nothing to corroborate the crossref against).
    """
    print("\n=== Strategy 2: Trainer/Energy Cross-Reference by Set+Number ===")

    updated = 0

    # 2a: Match by same set_id and number
    cur = conn.execute("""
        UPDATE cards SET name_en = (
            SELECT e.name FROM cards e
            WHERE e.language = 'en' AND e.number = cards.number
            AND LOWER(e.set_id) = LOWER(cards.set_id)
            AND e.supertype IN ('Trainer', 'Energy')
            LIMIT 1
        ) WHERE language = 'ja' AND name_en IS NULL
        AND name IS NOT NULL AND name != ''
        AND EXISTS (
            SELECT 1 FROM cards e
            WHERE e.language = 'en' AND e.number = cards.number
            AND LOWER(e.set_id) = LOWER(cards.set_id)
            AND e.supertype IN ('Trainer', 'Energy')
        )
    """)
    count_a = cur.rowcount
    conn.commit()
    print(f"  2a: Matched {count_a} cards by set_id + number")
    updated += count_a

    # 2b: Match by set_name and number (for sets with different IDs)
    cur = conn.execute("""
        UPDATE cards SET name_en = (
            SELECT e.name FROM cards e
            WHERE e.language = 'en' AND e.number = cards.number
            AND e.set_name = cards.set_name
            AND e.supertype IN ('Trainer', 'Energy')
            LIMIT 1
        ) WHERE language = 'ja' AND name_en IS NULL
        AND name IS NOT NULL AND name != ''
        AND EXISTS (
            SELECT 1 FROM cards e
            WHERE e.language = 'en' AND e.number = cards.number
            AND e.set_name = cards.set_name
            AND e.supertype IN ('Trainer', 'Energy')
        )
    """)
    count_b = cur.rowcount
    conn.commit()
    print(f"  2b: Matched {count_b} cards by set_name + number")
    updated += count_b

    return updated


def strategy_3_tcgdex_api(conn: sqlite3.Connection) -> int:
    """Strategy 3: TCGdex EN API fallback for remaining cards.

    Uses the JA API to get the card data, then looks up the same set+number
    in the EN API.
    """
    print("\n=== Strategy 3: TCGdex EN API Fallback ===")

    # Get remaining cards
    rows = conn.execute("""
        SELECT id, set_id, number, name
        FROM cards
        WHERE language = 'ja' AND name_en IS NULL
        ORDER BY set_id, number
    """).fetchall()

    if not rows:
        print("  No cards remaining to process")
        return 0

    print(f"  Attempting TCGdex API for {len(rows)} remaining cards...")

    # Build a set-level cache: fetch all cards in a JA set from TCGdex,
    # then look up the EN equivalent set
    sets_to_fetch = set()
    for row in rows:
        sets_to_fetch.add(row["set_id"])

    # Fetch EN set lookup from TCGdex
    try:
        resp = SESSION.get("https://api.tcgdex.net/v2/en/sets", timeout=15)
        resp.raise_for_status()
        {s["id"].lower(): s["id"] for s in resp.json()}
    except Exception as e:
        print(f"  Failed to fetch EN set list: {e}")

    updates = []
    api_calls = 0
    errors = 0

    for i, row in enumerate(rows):
        card_id = row["id"]
        set_id = row["set_id"]
        number = row["number"]

        # Try looking up the EN card directly from TCGdex EN API
        # The EN set ID might be different, so try a few approaches
        en_name = None

        # Approach 1: Try same set_id in EN API
        for try_set in [set_id, set_id.lower()]:
            if api_calls > 0 and api_calls % 50 == 0:
                time.sleep(1)  # Rate limit

            url = f"https://api.tcgdex.net/v2/en/cards/{try_set}-{number}"
            try:
                resp = SESSION.get(url, timeout=10)
                api_calls += 1
                if resp.status_code == 200:
                    data = resp.json()
                    en_name = data.get("name")
                    if en_name:
                        break
            except Exception:
                errors += 1
                continue

        if en_name:
            updates.append((en_name, card_id))

        # Commit in batches
        if len(updates) > 0 and len(updates) % 100 == 0:
            conn.executemany("UPDATE cards SET name_en = ? WHERE id = ?", updates[-100:])
            conn.commit()

        if (i + 1) % 200 == 0:
            print(f"  Progress: {i + 1}/{len(rows)} (found={len(updates)}, api_calls={api_calls}, errors={errors})")

    # Final batch
    if updates:
        conn.executemany("UPDATE cards SET name_en = ? WHERE id = ?", updates)
        conn.commit()

    print(f"  API calls: {api_calls}, errors: {errors}")
    print(f"  Updated {len(updates)} cards via TCGdex API")
    return len(updates)


def strategy_4_known_names(conn: sqlite3.Connection) -> int:
    """Strategy 4: Known name mappings + garbled name detection."""
    print("\n=== Strategy 4: Known Name Mappings + Garbled Name Detection ===")

    rows = conn.execute("""
        SELECT id, name, national_pokedex_numbers
        FROM cards
        WHERE language = 'ja' AND name_en IS NULL
    """).fetchall()

    updates = []
    for row in rows:
        ja_name = row["name"]
        if not ja_name:
            continue

        # Try garbled name resolution first (more specific)
        en_name = resolve_garbled_name(ja_name)
        if not en_name:
            en_name = resolve_known_name(ja_name)

        # If the name is already mostly English (Latin chars), use it as-is
        if not en_name and ja_name and re.match(r"^[A-Za-z]", ja_name):
            # The name is already in English or partially English
            # Clean up common patterns
            cleaned = ja_name
            # Fix "Surge's" -> "Lt. Surge's"
            cleaned = re.sub(r"^Surge's\b", "Lt. Surge's", cleaned)
            cleaned = re.sub(r"^Surgeの", "Lt. Surge's ", cleaned)
            # Fix numbers appended like "Voltorb -034/092" -> "Voltorb"
            cleaned = re.sub(r"\s*-\d+/\d+$", "", cleaned)
            # Fix "中t" suffix (garbled)
            cleaned = re.sub(r"中t$", "", cleaned)
            en_name = cleaned.strip()

        if en_name:
            updates.append((en_name, row["id"]))

    if updates:
        conn.executemany("UPDATE cards SET name_en = ? WHERE id = ?", updates)
        conn.commit()

    print(f"  Updated {len(updates)} cards via known/garbled name mappings")
    return len(updates)


def run_all_strategies(conn: sqlite3.Connection, skip_api: bool = False) -> int:
    """Run all backfill strategies on the given connection.

    Called by build_card_db.py during a fresh DB build, or standalone via main().
    Returns the total number of cards backfilled.
    """
    need_backfill = conn.execute("SELECT COUNT(*) FROM cards WHERE language = 'ja' AND name_en IS NULL").fetchone()[0]
    if need_backfill == 0:
        print("  All Japanese cards already have English names. Nothing to do.")
        return 0

    stats = {}
    stats["strategy_1_pokedex"] = strategy_1_pokedex(conn)
    stats["strategy_4_known_names"] = strategy_4_known_names(conn)
    stats["strategy_2_crossref"] = strategy_2_set_number_crossref(conn)
    if not skip_api:
        stats["strategy_3_api"] = strategy_3_tcgdex_api(conn)
    else:
        stats["strategy_3_api"] = 0
        print("\n=== Strategy 3: Skipped (--skip-api) ===")

    remaining = conn.execute("SELECT COUNT(*) FROM cards WHERE language = 'ja' AND name_en IS NULL").fetchone()[0]
    filled = need_backfill - remaining

    print("\n  Comprehensive backfill results:")
    print(f"    Pokedex mapping:     {stats['strategy_1_pokedex']:>5}")
    print(f"    Known/garbled names: {stats['strategy_4_known_names']:>5}")
    print(f"    Set+number crossref: {stats['strategy_2_crossref']:>5}")
    print(f"    TCGdex API:          {stats['strategy_3_api']:>5}")
    print(f"    Total backfilled:    {filled:>5}")
    print(f"    Remaining:           {remaining:>5}")

    return filled


def main():
    parser = argparse.ArgumentParser(description="Backfill English display names for Japanese Pokemon cards")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be updated without making changes")
    parser.add_argument("--skip-api", action="store_true", help="Skip the TCGdex API strategy (faster)")
    args = parser.parse_args()

    print(f"Database: {DB_PATH}")
    conn = get_connection()

    # Check current state
    total_ja = conn.execute("SELECT COUNT(*) FROM cards WHERE language = 'ja'").fetchone()[0]
    need_backfill = conn.execute("SELECT COUNT(*) FROM cards WHERE language = 'ja' AND name_en IS NULL").fetchone()[0]
    total_en = conn.execute("SELECT COUNT(*) FROM cards WHERE language = 'en'").fetchone()[0]

    print(f"\nTotal Japanese cards: {total_ja}")
    print(f"Cards needing name_en: {need_backfill}")
    print(f"English cards available for cross-reference: {total_en}")

    if need_backfill == 0:
        print("\nAll Japanese cards already have English names. Nothing to do.")
        conn.close()
        return

    if args.dry_run:
        print("\n*** DRY RUN - no changes will be made ***")
        conn.close()
        return

    run_all_strategies(conn, skip_api=args.skip_api)

    # Show sample of remaining unresolved cards
    remaining = conn.execute("SELECT COUNT(*) FROM cards WHERE language = 'ja' AND name_en IS NULL").fetchone()[0]
    if remaining > 0:
        print("\nSample of remaining unresolved cards:")
        sample = conn.execute("""
            SELECT id, name, supertype, national_pokedex_numbers, set_id
            FROM cards
            WHERE language = 'ja' AND name_en IS NULL
            ORDER BY set_id, number
            LIMIT 30
        """).fetchall()
        for r in sample:
            print(
                f"  {r['id']:25} {r['name'] or '(empty)':30} "
                f"type={r['supertype'] or 'NULL':10} "
                f"pokedex={r['national_pokedex_numbers'] or 'NULL':8} "
                f"set={r['set_id']}"
            )

    conn.close()


if __name__ == "__main__":
    main()
