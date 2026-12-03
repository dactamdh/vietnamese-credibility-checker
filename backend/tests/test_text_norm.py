from backend.utils.text_norm import (match_alias, match_key_entities, normalize_numbers, prepare, strip_diacritics,
                                     tokenize, tone_key)


def test_tone_placement_old_new_style():
    assert tone_key("hòa") == tone_key("hoà")
    assert tone_key("thủy") == tone_key("thuỷ")
    assert tone_key("Nga".lower()) != tone_key("ngã")


def test_d_to_d():
    assert strip_diacritics("Đà Nẵng đẹp") == "Da Nang dep"


def test_numbers():
    assert normalize_numbers("hỗ trợ 1,5 triệu đồng") == "hỗ trợ 1500000 đồng"
    assert normalize_numbers("1.500.000 đ") == "1500000 đ"
    assert normalize_numbers("2 tỷ USD và 500 nghìn") == "2000000000 USD và 500000"
    assert normalize_numbers("lãi 1,5%") == "lãi 1.5%"
    assert normalize_numbers("covid-19") == "covid-19"
    assert tokenize("1,5 triệu") == tokenize("1.500.000")


def test_word_boundary_no_substring():
    p = prepare("Người dân đổ xô mua mỹ phẩm ở ngã tư")
    assert not match_alias("Nga", p)          # 'Nga' không khớp 'ngã'
    assert not match_alias("hà", p)           # không khớp chuỗi con
    p2 = prepare("Nước đục sau mưa lớn")
    assert not match_alias("Đức", p2)


def test_multi_syllable_strip_and_unaccented():
    assert match_alias("thành phố hồ chí minh", prepare("Tại Thanh pho Ho Chi Minh hôm nay"))
    p = prepare("chinh phu thong bao ho tro 1,5 trieu dong cho nguoi dan tp.hcm")
    assert p.unaccented
    assert match_alias("Chính phủ", p)
    assert match_alias("1,5 triệu", p)


def test_key_entities_and_or():
    text = "Sài Gòn: Ngân hàng Nhà nước hỗ trợ 1.500.000 đồng mỗi người"
    m = match_key_entities("tp.hcm|thành phố hồ chí minh|sài gòn; ngân hàng nhà nước; 1,5 triệu", text)
    assert m.all_matched and m.matched_list() == ["sài gòn", "ngân hàng nhà nước", "1,5 triệu"]
    m2 = match_key_entities("ngân hàng nhà nước; 2 triệu", text)
    assert not m2.all_matched and m2.groups[1][1] is None


def test_empty_key_entities_never_match():
    assert not match_key_entities("", "bất kỳ nội dung nào").all_matched
    assert not match_key_entities(None, "bất kỳ nội dung nào").all_matched


def test_number_variants_from_review():
    for t in ("hỗ trợ 1.5 triệu đồng", "hỗ trợ 1,5tr", "hỗ trợ 1.500.000đ", "hỗ trợ 1500 nghìn"):
        assert match_alias("1,5 triệu", prepare(t)), t
    assert match_alias("20 triệu", prepare("thưởng 20tr"))
    assert match_alias("500 nghìn", prepare("giảm 500k"))
    assert normalize_numbers("1.500 người") == "1500 người"   # dấu chấm + 3 chữ số vẫn là phân nhóm nghìn


def test_number_edge_cases_round2():
    assert normalize_numbers("Phiên bản 2.0.1 ra mắt") == "Phiên bản 2.0.1 ra mắt"
    assert normalize_numbers("192.168.1.1") == "192.168.1.1"
    assert normalize_numbers("2 ti đồng") == "2000000000 đồng"
    assert normalize_numbers("mua 2 ti vi") == "mua 2 ti vi"      # 'ti vi' không phải tỉ
    assert normalize_numbers("giá 1.500.000.") == "giá 1500000."


SAPO = ("Bộ Tài chính cho biết từ ngày 1/1/2027 sẽ áp dụng mức thuế mới đối với hoạt động kinh doanh trên nền tảng số, "
        "trong khi giao dịch chuyển khoản cá nhân thông thường không thuộc diện chịu thuế theo quy định hiện hành")


def test_alignment_tolerates_edits_and_reports_diff():
    from backend.utils.text_norm import align_reference
    pad = "Chia sẻ gấp cho mọi người cùng biết. "
    same = align_reference(SAPO, pad + SAPO + " Nguồn: sưu tầm")
    assert same.coverage == 1.0 and same.identical and same.diffs == []
    edited = align_reference(SAPO, pad + SAPO.replace("không thuộc", "thuộc") + " Nguồn: sưu tầm")
    assert edited.coverage >= 0.97 and not edited.identical
    assert edited.diffs == [("delete", "không", "")]
    num = align_reference(SAPO, SAPO.replace("2027", "2026"))
    assert ("replace", "2027", "2026") in num.diffs


def test_alignment_separates_rewrite():
    from backend.utils.text_norm import align_reference
    rewrite = ("Theo Bộ Tài chính, giao dịch chuyển khoản cá nhân thông thường không phải chịu thuế; mức thuế mới chỉ "
               "áp dụng cho hoạt động kinh doanh trên nền tảng số từ ngày 1/1/2027")
    r = align_reference(SAPO, rewrite)
    assert r.coverage < 0.6 and r.longest_block < 15


def test_alignment_tone_placement_is_not_a_diff():
    from backend.utils.text_norm import align_reference
    r = align_reference("Thanh Hóa hòa giải tranh chấp đất đai", "Tin: Thanh Hoá hoà giải tranh chấp đất đai")
    assert r.identical and r.coverage == 1.0


def test_alignment_edit_at_edge_keeps_replacement_side():
    from backend.utils.text_norm import align_reference
    r = align_reference(SAPO, SAPO.replace("Bộ Tài chính cho biết", "Ngân hàng cho biết", 1))
    assert r.diffs == [("replace", "bộ tài chính", "ngân hàng")]
    r = align_reference(SAPO, SAPO.replace(" hiện hành", ""))
    assert r.diffs == [("delete", "hiện hành", "")]


def test_alignment_intro_words_do_not_inflate_coverage():
    from backend.utils.text_norm import align_reference
    intro = "Nóng: Bộ Tài chính vừa có thông báo mới, mọi người cần biết về thuế và các giao dịch hiện hành hôm nay. "
    r = align_reference(SAPO, intro + SAPO.replace("Bộ Tài chính cho biết", "Có tin cho biết", 1))
    assert r.coverage < 1.0 and not r.identical
    assert all(d[0] != "insert" for d in r.diffs) and r.diffs[0][1] == "bộ tài chính"


def test_count_words_ignores_standalone_symbols():
    from backend.utils.text_norm import count_words
    assert count_words("🔥 ❌ ... - !!!") == 0
    assert count_words("🔥NO.1 HOTSEARCH WEIBO🔥") == 3          # emoji dính chữ vẫn tính theo cụm có chữ
    assert count_words("Bị chính chủ gọi tên còn không buồn reply ❌") == 9
    assert count_words("NHIỀU LẦN ... VỚI ALICE HUANG") == 5
