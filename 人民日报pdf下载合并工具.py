"""
人民日报PDF下载合并工具
功能：接收YYYYMMDD格式日期参数，解析当日各版面PDF链接并批量下载，
      使用PyPDF2按顺序合并为单个PDF文件，具备完整错误处理与进度提示。
作者：AI助手
时间：2026-02-12
"""

import os
import sys
import re
import argparse
import requests
from bs4 import BeautifulSoup
from datetime import datetime, date
import PyPDF2
from urllib.parse import urljoin
import shutil


def parse_arguments():
    """
    解析命令行参数，获取用户输入的日期字符串（YYYYMMDD格式）
    
    Returns:
        str: 格式为YYYYMMDD的日期字符串
    
    Raises:
        SystemExit: 当参数缺失或格式不正确时自动退出并显示帮助信息
    """
    parser = argparse.ArgumentParser(
        description="下载指定日期的《人民日报》所有版面PDF并合并为一个文件"
    )
    parser.add_argument("date_str", help="目标日期，格式为 YYYYMMDD，例如：20260212")
    args = parser.parse_args()
    return args.date_str


def validate_date_input(date_str):
    """
    验证日期字符串格式及有效性
    
    Args:
        date_str (str): 用户输入的日期字符串
    
    Returns:
        tuple: (是否有效, 错误消息 或 None)
               若有效则返回 (True, None)，否则返回 (False, 错误原因)
    """
    # 检查是否为8位纯数字
    if not re.match(r"^\d{8}$", date_str):
        return False, "请输入有效的8位日期，格式为YYYYMMDD"

    try:
        # 尝试解析为日期对象
        target_date = datetime.strptime(date_str, "%Y%m%d").date()
    except ValueError:
        return False, "您输入的日期无效，请检查月份与日期是否匹配"

    # 检查是否为未来日期
    if target_date > date.today():
        return False, "无法获取尚未发布的报纸，请输入今天或过去的日期"

    return True, None


def construct_paper_urls(date_str):
    """
    构造人民日报首页和各版面页的基础URL
    
    Args:
        date_str (str): YYYYMMDD格式的日期字符串
    
    Returns:
        dict: 包含 'index'（首页）和 'base'（版面页基础路径）的URL字典
    """
    year, month, day = date_str[:4], date_str[4:6], date_str[6:]
    base_url = f"http://paper.people.com.cn/rmrb/html/{year}-{month}/{day}/"
    index_url = base_url + "nbs.D110000renmrb_01.htm"
    return {
        "index": index_url,
        "base": base_url
    }


def fetch_page_content(url, timeout=10):
    """
    获取指定URL的页面内容
    
    Args:
        url (str): 目标网页地址
        timeout (int): 请求超时时间（秒）
    
    Returns:
        str: 页面HTML内容，失败时返回None
    
    Note:
        设置User-Agent以模拟浏览器访问，降低被拦截风险
    """
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36'
    }
    try:
        response = requests.get(url, headers=headers, timeout=timeout)
        response.raise_for_status()
        response.encoding = 'utf-8'  # 显式设置编码
        return response.text
    except requests.exceptions.RequestException as e:
        print(f"❌ 错误：请求失败 — {e}")
        return None


def extract_page_links(html_content, base_url):
    """
    从首页HTML中提取所有版面页面链接
    
    Args:
        html_content (str): 首页HTML文本
        base_url (str): 基础URL用于拼接相对路径
    
    Returns:
        list: 版面页面的完整URL列表，如 ['...page_01.htm', ...]
              若无结果则返回空列表
    """
    soup = BeautifulSoup(html_content, 'html.parser')
    page_links = []

    # 查找所有可能包含版面链接的<a>标签（常见id为pageLink）
    for link in soup.find_all('a', id='pageLink'):
        href = link.get('href')
        if href:
            full_url = urljoin(base_url, href)
            page_links.append(full_url)

    # 备用选择器：查找class包含"pageLink"或其他常见模式的链接
    if not page_links:
        for link in soup.select('a[href*="page"]'):
            href = link.get('href')
            if href and re.search(r'page.*?\.htm', href, re.I):
                full_url = urljoin(base_url, href)
                page_links.append(full_url)

    return list(set(page_links))  # 去重


def extract_pdf_url_from_page(html_content, base_url):
    """
    从单个版面页面中提取PDF下载链接
    
    Args:
        html_content (str): 版面页面HTML内容
        base_url (str): 基础URL用于拼接相对路径
    
    Returns:
        str: 完整的PDF下载链接，未找到则返回None
    """
    soup = BeautifulSoup(html_content, 'html.parser')

    # 查找指向PDF的链接
    for a_tag in soup.find_all('a', href=True):
        href = a_tag['href']
        if href.lower().endswith('.pdf'):
            return urljoin(base_url, href)

    # 检查是否有嵌入式PDF对象（备用方案）
    for embed in soup.find_all('embed', src=True):
        src = embed['src']
        if src.lower().endswith('.pdf'):
            return urljoin(base_url, src)

    return None


def create_temp_directory(date_str):
    """
    创建临时文件夹用于存储下载的PDF文件
    
    Args:
        date_str (str): YYYYMMDD格式的日期字符串
    
    Returns:
        str: 临时目录路径
    
    Raises:
        OSError: 创建目录失败时抛出异常（由调用方捕获）
    """
    temp_dir = f"temp_rmrb_{date_str}"
    if not os.path.exists(temp_dir):
        os.makedirs(temp_dir)
    return temp_dir


def download_single_pdf(pdf_url, save_path, timeout=15):
    """
    下载单个PDF文件（流式下载避免内存溢出）
    
    Args:
        pdf_url (str): PDF文件的完整URL
        save_path (str): 本地保存路径
        timeout (int): 下载超时时间
    
    Returns:
        bool: 下载成功返回True，失败返回False
    """
    try:
        with requests.get(pdf_url, stream=True, timeout=timeout) as response:
            response.raise_for_status()
            with open(save_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    f.write(chunk)
        return True
    except Exception as e:
        print(f"⚠️ 警告：下载失败 {os.path.basename(save_path)} — {e}")
        return False


def batch_download_pdfs(page_urls, temp_dir):
    """
    批量下载所有版面的PDF文件
    
    Args:
        page_urls (list): 版面页面URL列表
        temp_dir (str): 临时目录路径
    
    Returns:
        list: 成功下载的文件路径列表
    """
    downloaded_files = []
    total_pages = len(page_urls)

    print(f"📥 正在准备下载 {total_pages} 个版面的PDF文件...")
    
    for idx, page_url in enumerate(page_urls, start=1):
        # 提取版面代码（如 A01、B02），用于命名
        match = re.search(r'/([^/]+?)\.pdf$', page_url)
        if not match:
            match = re.search(r'page(?:_)?(.*?)\.htm', page_url, re.I)
            page_code = (match.group(1).upper() if match else f"P{idx:02d}")
            filename = f"{page_code}.pdf"
        else:
            filename = match.group(1).upper() + ".pdf"

        save_path = os.path.join(temp_dir, filename)

        print(f"  [{idx}/{total_pages}] 正在下载 {filename}...", end="", flush=True)

        # 获取该版面页的HTML以提取真实PDF链接
        page_html = fetch_page_content(page_url)
        if not page_html:
            print(" ❌ 页面获取失败")
            continue

        pdf_url = extract_pdf_url_from_page(page_html, page_url.rsplit('/', 1)[0] + '/')
        if not pdf_url:
            print(" ❌ 未找到PDF链接")
            continue

        success = download_single_pdf(pdf_url, save_path)
        if success:
            print(" ✅ 成功")
            downloaded_files.append(save_path)
        else:
            print(" ❌ 失败")

    return downloaded_files


def merge_pdfs(file_list, output_path):
    """
    使用PyPDF2将多个PDF文件按顺序合并为一个文件
    
    Args:
        file_list (list): 待合并的PDF文件路径列表（已排序）
        output_path (str): 合并后输出文件路径
    
    Returns:
        bool: 合并成功返回True，失败返回False
    
    Note:
        自动按文件名升序排列确保版面顺序正确（A01 → A02 → ...）
    """
    if not file_list:
        print("❌ 错误：没有可合并的PDF文件")
        return False

    merger = PyPDF2.PdfMerger()

    try:
        # 确保文件按名称排序
        sorted_files = sorted(file_list)

        for pdf_path in sorted_files:
            try:
                with open(pdf_path, 'rb') as f:
                    merger.append(f)
            except PyPDF2.errors.PdfReadError as e:
                print(f"⚠️ 警告：无法读取PDF文件 {pdf_path}，可能已损坏 — {e}")
                continue
            except Exception as e:
                print(f"⚠️ 警告：打开文件失败 {pdf_path} — {e}")
                continue

        # 写入最终文件
        with open(output_path, 'wb') as output_file:
            merger.write(output_file)

        print(f"📄 正在合并共 {len(sorted_files)} 个PDF文件...")
        return True

    except Exception as e:
        print(f"❌ 错误：合并过程中发生异常 — {e}")
        return False

    finally:
        merger.close()


def cleanup_temp_directory(temp_dir):
    """
    清理临时下载目录
    
    Args:
        temp_dir (str): 临时目录路径
    
    Note:
        即使删除失败也不中断主流程，仅输出警告
    """
    try:
        if os.path.exists(temp_dir):
            shutil.rmtree(temp_dir)
            print(f"🗑️ 临时文件夹 {temp_dir} 已清理")
    except Exception as e:
        print(f"⚠️ 警告：无法删除临时文件夹 {temp_dir} — {e}")


def main():
    """主函数：协调整个处理流程"""
    print("📰 人民日报PDF下载合并工具启动...")

    # 1. 接收并验证参数
    date_str = parse_arguments()
    is_valid, error_msg = validate_date_input(date_str)
    if not is_valid:
        print(f"❌ 错误：{error_msg}")
        sys.exit(1)

    print(f"✅ 正在处理日期：{date_str}")

    # 2. 构造URL并获取首页内容
    urls = construct_paper_urls(date_str)
    print(f"🔍 正在获取 {date_str[:4]}年{date_str[4:6]}月{date_str[6:]}日 各版面链接...")
    index_html = fetch_page_content(urls["index"])
    if not index_html:
        print("❌ 错误：无法获取报纸首页，请检查网络连接或网址是否有效")
        sys.exit(1)

    # 检查是否存在“无此版面”等提示（节假日停刊等情况）
    if "无此版面" in index_html or "not found" in index_html.lower():
        print("❌ 该日期可能未发布报纸（如节假日停刊），请尝试其他日期")
        sys.exit(1)

    # 3. 提取所有版面页面链接
    page_urls = extract_page_links(index_html, urls["base"])
    if not page_urls:
        print("❌ 未找到任何版面链接，可能是网页结构变更或当日无数据")
        sys.exit(1)

    print(f"🔗 共发现 {len(page_urls)} 个版面")

    # 4. 创建临时目录并批量下载PDF
    try:
        temp_dir = create_temp_directory(date_str)
    except OSError as e:
        print(f"❌ 错误：无法创建临时目录 — {e}")
        sys.exit(1)

    downloaded_files = batch_download_pdfs(page_urls, temp_dir)

    if not downloaded_files:
        print("❌ 所有PDF下载均失败，无法进行合并")
        cleanup_temp_directory(temp_dir)
        sys.exit(1)

    # 5. 合并PDF
    output_filename = f"rmrb_{date_str}.pdf"
    if merge_pdfs(downloaded_files, output_filename):
        print(f"✅ 成功！合并文件已保存至：{os.path.abspath(output_filename)}")
    else:
        print(f"❌ 合并失败，但原始PDF已保存在：{os.path.abspath(temp_dir)}")
        sys.exit(1)

    # 6. 清理临时文件
    cleanup_temp_directory(temp_dir)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n⚠️  用户中断操作")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ 未预期的错误：{e}")
        sys.exit(1)